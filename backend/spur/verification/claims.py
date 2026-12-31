"""Check claims against the ledger with plain code, before any model gives an opinion."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from spur.tools.toolbox import Toolbox, ToolError, Value
from spur.verification.numbers import (
    IDS,
    Allowed,
    amounts_beside_a_percentage,
    fits,
    plain_text,
    unsupported,
)

RECORD = re.compile(r"^[TAW]-\d+$")
FACT = re.compile(r"^F(\d+)\.(\w+)$")
ACCOUNT = re.compile(r"\bA-\d+\b")
KINDS = {"T": "transaction", "A": "account", "W": "watchlist", "F": "fact"}
BEHAVIOUR_TOOLS = {"account_history", "money_trail", "list_payments"}
NEUTRAL_FACTS = {"payments_just_under_10000_usd", "cash_payments"}
EARLIER_RELATION = "earlier_payments_between_sides"
USUAL_SIZE = {"typical_payment_usd_before", "typical_payment_usd_since"}
SIZE_FACTS = USUAL_SIZE | {
    f"{fact}_{way}_{period}"
    for fact in ("about_usd", "payments")
    for way in ("in", "out")
    for period in ("before", "since")
}
FIXED_HOURS = {"money_trail": (24, 72), "find_relays": (72,)}
FIXED_AMOUNTS = {"payments_just_under_10000_usd": (9_000, 10_000)}
OPINION = re.compile(
    r",\s+(?:and |thus |thereby |which )*(?:is |are )?(?:indicat|suggest|demonstrat|show"
    r"|imply|impli|reflect|reduc|support|consistent with)[^\d]*$",
    re.I,
)
ALERT_DATE = re.compile(r"(\balerts? (?:on|at|of|from) )(\d{4}-\d\d-\d\d(?: \d\d:\d\d)?)", re.I)
MAX_EVIDENCE = 8
WITHIN_TOLERANCE = re.compile(r"\bwithin 10\s?(%|per ?cent)", re.I)


class Draft(BaseModel):
    """A claim as the agent wrote it, before any check."""

    claim: str = Field(min_length=10, max_length=300)
    stance: Literal["suspicious", "innocent", "neutral"]
    evidence: list[str] = Field(
        min_length=1,
        max_length=8,
        description="IDs copied exactly from the evidence, such as F2.senders, T-123 or A-45",
    )
    confidence: float = Field(ge=0, le=1)

    @field_validator("claim")
    @classmethod
    def _plain(cls, claim: str) -> str:
        """Cut an opinion after the fact, such as ", indicating regular business"."""
        claim = plain_text(claim)
        fact = OPINION.sub("", claim)
        return fact if len(fact) >= 10 else claim


class LedgerEntry(BaseModel):
    """One tool call that really happened, and what it returned."""

    number: int
    tool: str
    inputs: dict[str, Any]
    facts: dict[str, Value]
    records: list[str]
    rows: dict[str, Any]


@dataclass
class Checked:
    draft: Draft
    values: dict[str, Value]
    allowed: Allowed
    problem: str | None = None
    by_code_only: bool = False


def only_about_size(names: Iterable[str], tools: dict[str, str]) -> bool:
    """True if a claim rests on nothing but amounts and counts compared with the usual size.

    Many normal accounts sometimes pay more than usual, so this alone says little (D-067). New
    partners, money that is passed on, loops and silence are other facts, and count in full.
    """
    facts = [name.partition(".") for name in names]
    return any(fact in USUAL_SIZE for _, _, fact in facts) and all(
        tools.get(call) == "account_history" and fact in SIZE_FACTS for call, _, fact in facts
    )


class ClaimChecker:
    """Uses freshly loaded data, so a changed or invented record is noticed."""

    def __init__(self, ledger: list[LedgerEntry], toolbox: Toolbox) -> None:
        self.ledger = {entry.number: entry for entry in ledger}
        self.returned = {record for entry in ledger for record in entry.records}
        self.toolbox = toolbox
        self.payments = {p.transaction_id: p for p in toolbox.data.payments}
        self.watchlist = {entry.watchlist_id for entry in toolbox.data.watchlist}
        self._repeated: dict[int, dict[str, Value]] = {}

    def check(self, draft: Draft) -> Checked:
        """Test in order: the ID was returned, it exists, facts repeat, and numbers match."""
        checked = Checked(draft, {}, Allowed())
        draft.evidence = self._written_out(draft.evidence)
        innocent = draft.stance == "innocent" and self._about_behaviour(draft)
        records = [item for item in draft.evidence if RECORD.match(item)]
        for item in draft.evidence:
            if problem := (
                self._check_record(item, checked.allowed)
                if RECORD.match(item)
                else self._check_fact(item, checked)
            ):
                checked.problem = problem
                return checked
        for kind in "TAW":
            checked.allowed.add_count(r for r in set(records) if r.startswith(kind))
        cited = [self.payments[int(item[2:])] for item in set(records) if item.startswith("T")]
        if len(cited) == 2:
            gap = abs((cited[0].occurred_at - cited[1].occurred_at).total_seconds()) / 3600
            checked.allowed.hours.add(round(gap, 1))
        for mentioned in IDS.findall(draft.claim):
            if RECORD.match(mentioned) and mentioned not in self.returned:
                checked.problem = f"No tool returned {mentioned}"
                return checked
        text = ALERT_DATE.sub(self._without_known_date, draft.claim)
        if unsupported(text, checked.allowed):
            self._cite_payments_between(checked)
        if wrong := unsupported(text, checked.allowed):
            checked.problem = f"Not in the cited evidence: {', '.join(wrong)}"
        elif self._mixes_measures(checked):
            checked.problem = "The percentage and the amount do not measure the same money"
        elif owner := self._other_account(checked):
            checked.problem = f"The cited numbers belong to {owner}, which the claim does not name"
        elif self._says_nothing(checked) or (draft.stance == "innocent" and not innocent):
            draft.stance = "neutral"
        return checked

    def _written_out(self, evidence: list[str]) -> list[str]:
        """Replace the name of a list, such as F4.largest_in, by the payments in that list."""
        result: list[str] = []
        for item in evidence:
            match = FACT.match(item)
            entry = self.ledger.get(int(match[1])) if match else None
            rows = entry.rows.get(match[2]) if entry and match[2] not in entry.facts else None
            if isinstance(rows, list) and rows and all("id" in row for row in rows):
                result += [row["id"] for row in rows]
            else:
                result.append(item)
        return list(dict.fromkeys(result))[:MAX_EVIDENCE]

    def _without_known_date(self, found: re.Match[str]) -> str:
        """The dates of the first and last alert are known to everyone, so they need no citation."""
        known = (self.toolbox.data.first_alert_at, self.toolbox.data.last_alert_at)
        shown = any(f"{day:%Y-%m-%d %H:%M}".startswith(found[2]) for day in known)
        return found[1] if shown else found[0]

    def _cite_payments_between(self, checked: Checked) -> None:
        """Add the payments between the accounts that a claim names, if a tool returned them.

        Agents often describe such a payment and forget its ID. The second check then sees it too.
        """
        draft, named = checked.draft, set(ACCOUNT.findall(checked.draft.claim))
        between = [
            f"T-{p.transaction_id}"
            for p in self.payments.values()
            if p.from_account_id != p.to_account_id
            and {f"A-{p.from_account_id}", f"A-{p.to_account_id}"} <= named
        ]
        missing = [i for i in between if i in self.returned and i not in draft.evidence]
        if len(draft.evidence) + len(missing) > MAX_EVIDENCE:
            return
        for item in missing:
            self._check_record(item, checked.allowed)
        draft.evidence = [*draft.evidence, *missing]

    def _mixes_measures(self, checked: Checked) -> bool:
        """A percentage from a trail or relay may stand only beside amounts of the same one."""
        trails = [
            self.ledger[int(name[1:].split(".")[0])] for name in checked.values if "percent" in name
        ]
        trails = [entry for entry in trails if entry.tool in ("money_trail", "find_relays")]
        totals = [v for entry in trails for name, v in entry.facts.items() if "usd" in name]
        amounts = amounts_beside_a_percentage(checked.draft.claim) if trails else []
        return any(not any(fits(a, 1, total) for total in totals) for a in amounts)

    def _other_account(self, checked: Checked) -> str | None:
        """Numbers of one account may not be told about another one."""
        named = set(ACCOUNT.findall(checked.draft.claim))
        for item in checked.values:
            entry = self.ledger[int(item[1:].split(".")[0])]
            owner = entry.inputs.get("account")
            if ".best_" in item:
                owner = entry.facts["best_through"]
            if named and owner and owner not in named:
                return str(owner)
        return None

    def _says_nothing(self, checked: Checked) -> bool:
        """Facts that do not tell laundering from normal cases, and searches that found nothing."""
        facts = [(item.split(".")[1], value) for item, value in checked.values.items()]
        return bool(facts) and all(
            name in NEUTRAL_FACTS or (name in ("relays", EARLIER_RELATION) and value == 0)
            for name, value in facts
        )

    def _about_behaviour(self, draft: Draft) -> bool:
        """A clean watchlist, no pattern, a relay or a type of business is not innocent evidence.

        Facts since the alert describe the alerted payments, so they cannot vouch for themselves.
        """
        cited = [match for item in draft.evidence if (match := FACT.match(item))]
        facts = [
            (self.ledger[int(match[1])].tool, match[2])
            for match in cited
            if int(match[1]) in self.ledger
        ]
        if facts and all(name.endswith("_since") for _, name in facts):
            return False
        return any(item.startswith("T-") for item in draft.evidence) or any(
            tool in BEHAVIOUR_TOOLS or name == EARLIER_RELATION for tool, name in facts
        )

    def _check_record(self, item: str, allowed: Allowed) -> str | None:
        if item not in self.returned:
            return f"No tool returned {item}"
        number = int(item[2:])
        if item[0] == "T":
            payment = self.payments.get(number)
            if payment is None:
                return f"{item} does not exist in the data"
            allowed.add_payment(payment)
            if alert := self.toolbox.data.alerts.get(number):
                allowed.percents.add(round(100 * alert.score, 1))
        elif item[0] == "A" and number not in self.toolbox.data.accounts:
            return f"{item} does not exist in the data"
        elif item[0] == "W" and number not in self.watchlist:
            return f"{item} does not exist in the data"
        return None

    def _check_fact(self, item: str, checked: Checked) -> str | None:
        """Calculate the fact again from the data and compare it with the ledger."""
        match = FACT.match(item)
        entry = self.ledger.get(int(match[1])) if match else None
        if match is None or entry is None or match[2] not in entry.facts:
            return f"No tool returned {item[:60]}"
        if entry.number not in self._repeated:
            try:
                self._repeated[entry.number] = self.toolbox.run(entry.tool, entry.inputs).facts
            except ToolError:
                self._repeated[entry.number] = {}
        value = entry.facts[match[2]]
        if self._repeated[entry.number].get(match[2]) != value:
            return f"{item} gave a different value when calculated again"
        checked.values[item] = value
        checked.allowed.add_fact(match[2], value)
        if entry.tool == "customer_profile":
            for text in entry.facts.values():
                if isinstance(text, str):
                    checked.allowed.add_text(text)
        checked.allowed.hours.update(FIXED_HOURS.get(entry.tool, ()))
        checked.allowed.numbers.update(FIXED_AMOUNTS.get(match[2], ()))
        if entry.tool == "find_relays" and WITHIN_TOLERANCE.search(checked.draft.claim):
            checked.allowed.percents.add(10)
        return None


def evidence_items(ids: list[str]) -> list[dict[str, str]]:
    return [{"type": KINDS[item[0]], "id": item} for item in ids if item[:1] in KINDS]
