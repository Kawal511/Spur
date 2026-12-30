"""Choose how to draw a piece of evidence, from the evidence itself.

An AI never picks a chart and never sends a number to the page. Each claim names the records that it
rests on. Fixed rules read those names, and the page draws the matching records from the database.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel

from spur.api.access import Database, role_needed
from spur.api.cases import READERS, CaseId, FindingView, PaymentView, find_case, rows

Kind = Literal[
    "split", "loop", "collected", "spread", "held", "in_out", "before_after", "amounts",
    "customers", "watchlist", "flagged",
]  # fmt: skip
ORDER: list[Kind] = [
    "split", "loop", "collected", "spread", "held", "in_out", "before_after", "amounts",
    "customers", "watchlist", "flagged",
]  # fmt: skip
SHAPES: dict[str, Kind] = {
    "scatter-gather": "split", "cycle": "loop", "fan-in": "collected",
    "gather-scatter": "collected", "fan-out": "spread",
}  # fmt: skip
TOOLS: dict[str, Kind] = {
    "find_relays": "held", "money_trail": "in_out", "account_history": "before_after",
    "customer_profile": "customers", "check_watchlist": "watchlist", "list_payments": "amounts",
    "case_overview": "flagged",
}  # fmt: skip
WHY: dict[Kind, str] = {
    "split": "Bands, because this is about how the money was split",
    "loop": "A loop, because the money returned to where it started",
    "collected": "A fan, because many accounts paid the same one",
    "spread": "A fan, because one account paid many others",
    "held": "A time line, because this is about how long the money stayed",
    "in_out": "Two bars, because this compares money in with money out",
    "before_after": "Before and after, because this is about a change",
    "amounts": "Bars, because this is about the size of payments",
    "customers": "A comparison, because this is about who the customers are",
    "watchlist": "A list, because each owner was checked by name",
    "flagged": "Key figures, because this is about all flagged payments together",
}
RULES = "Pattern rules"
router = APIRouter(prefix="/cases", tags=["evidence"], dependencies=[role_needed(*READERS)])


class Customer(BaseModel):
    account_id: int
    owner: str
    bank: str
    kind: str
    sector: str
    size: str
    segment: str
    customer_since: date
    owner_accounts: int


class FactSet(BaseModel):
    tool: str
    account_id: int | None
    facts: dict[str, Any]


class View(BaseModel):
    kind: Kind
    why: str
    payments: list[PaymentView]
    accounts: list[Customer]
    facts: list[FactSet]


class Evidence(BaseModel):
    view: View
    claims: list[FindingView]
    found_by: list[str]


@dataclass
class Choice:
    kind: Kind
    payments: set[int] = field(default_factory=set)
    accounts: set[int] = field(default_factory=set)
    calls: set[int] = field(default_factory=set)


def number(item: str) -> int:
    return int(item.split("-")[1])


def choose(ids: list[str], calls: dict[int, dict[str, Any]]) -> Choice:
    """The tool that most of the cited facts come from decides. Payments alone become bars."""
    payments = {number(item) for item in ids if item.startswith("T-")}
    accounts = {number(item) for item in ids if item.startswith("A-")}
    facts = [item for item in ids if item.startswith("F") and "." in item]
    cited = [int(item[1:].split(".")[0]) for item in facts]
    cited = [n for n in cited if n in calls]
    choice = Choice("amounts" if payments else "customers" if accounts else "flagged")
    if cited:
        votes = Counter(calls[n]["tool"] for n in cited)
        tool = votes.most_common(1)[0][0]
        used = {n for n in cited if calls[n]["tool"] == tool}
        choice = Choice(TOOLS.get(tool, "flagged"), calls=used)
        if tool == "find_patterns":
            named = {item.split(".")[1].removesuffix("_size").replace("_", "-") for item in facts}
            shape = best_shape(calls[min(used)], named & SHAPES.keys())
            if shape:
                return from_shape(shape, min(used))
            choice = Choice("flagged", calls=used)
        elif tool == "find_relays" and calls[min(used)]["result"].get("relays"):
            relay = calls[min(used)]["result"]["relays"][0]
            choice.payments = {number(relay["in"]["id"]), number(relay["out"]["id"])}
        for n in used:
            if account := calls[n]["inputs"].get("account"):
                choice.accounts.add(number(account))
    choice.payments |= payments
    choice.accounts |= accounts
    return choice


def best_shape(call: dict[str, Any], names: set[str] | None = None) -> dict[str, Any] | None:
    found = {s["shape"]: s for s in call["result"].get("shapes", []) if s["shape"] in SHAPES}
    return next((found[n] for n in SHAPES if n in found and (not names or n in names)), None)


def from_shape(shape: dict[str, Any], call: int) -> Choice:
    payments = {number(item) for item in shape["payments"]}
    return Choice(SHAPES[shape["shape"]], payments, {number(shape["centre"])}, {call})


def read_calls(db: Database, run_id: Any) -> dict[int, dict[str, Any]]:
    found = rows(
        db,
        """SELECT number, agent, tool, inputs, facts, result FROM ops.tool_calls
           WHERE run_id = %s ORDER BY number""",
        (run_id,),
    )
    return {call["number"]: call for call in found}


WHOLE_SHAPES: tuple[Kind, ...] = ("split", "collected", "spread")
SAME_PAIRS = """
SELECT t.transaction_id, t.occurred_at, t.from_account_id, t.to_account_id
FROM ops.cases c JOIN core.transactions t ON (t.from_account_id = ANY(%(from)s)
    AND t.to_account_id = ANY(%(to)s))
WHERE c.case_id = %(case)s AND t.in_main_period AND t.occurred_at <= c.visible_until
    AND t.occurred_at >= c.first_alert_at - interval '72 hours'
    AND t.from_account_id <> t.to_account_id
"""


def whole_shape(db: Database, case_id: int, choice: Choice) -> set[int]:
    """The pattern tool names one payment for each pair. A picture needs all of their money.

    A split also gets the accounts whose first payment was not flagged, but that sit between the
    same first and last account.
    """
    named = rows(
        db,
        """SELECT from_account_id AS sender, to_account_id AS receiver FROM core.transactions
           WHERE transaction_id = ANY(%s)""",
        (sorted(choice.payments),),
    )
    senders = {row["sender"] for row in named}
    receivers = {row["receiver"] for row in named}
    values = {"case": case_id, "from": sorted(senders), "to": sorted(receivers)}
    if choice.kind != "split":
        pairs = {(row["sender"], row["receiver"]) for row in named}
        found = rows(db, SAME_PAIRS, values)
        return {
            p["transaction_id"]
            for p in found
            if (p["from_account_id"], p["to_account_id"]) in pairs
        }
    first, last = sorted(senders - receivers), sorted(receivers - senders)
    inside = rows(db, "SELECT account_id FROM ops.case_accounts WHERE case_id = %s", (case_id,))
    members = sorted({row["account_id"] for row in inside})
    out = rows(db, SAME_PAIRS, values | {"from": first, "to": members})
    into = rows(db, SAME_PAIRS, values | {"from": members, "to": last})
    begins = {
        p["to_account_id"]: p["occurred_at"]
        for p in sorted(out, key=lambda p: p["occurred_at"], reverse=True)
    }
    onward = [
        p
        for p in into
        if p["occurred_at"] >= begins.get(p["from_account_id"], p["occurred_at"].max)
    ]
    middles = {p["from_account_id"] for p in onward}
    return {
        p["transaction_id"] for p in [*onward, *(p for p in out if p["to_account_id"] in middles)]
    }


def draw(db: Database, case_id: int, choice: Choice, calls: dict[int, dict[str, Any]]) -> View:
    """Read the records behind a choice. Nothing here comes from the text of a claim."""
    if choice.kind in WHOLE_SHAPES and choice.payments:
        choice.payments |= whole_shape(db, case_id, choice)
    payments = rows(
        db,
        """SELECT t.transaction_id, t.occurred_at, t.from_account_id, t.to_account_id,
               trim_scale(t.amount_paid)::text AS paid, t.paid_currency::text,
               trim_scale(t.amount_received)::text AS received, t.received_currency::text,
               t.payment_format::text, n.note, sender.display_name AS from_owner,
               receiver.display_name AS to_owner,
               EXISTS (SELECT 1 FROM ops.case_alerts JOIN ops.alerts a USING (alert_id)
                   WHERE case_id = c.case_id AND a.transaction_id = t.transaction_id) AS is_alert
           FROM ops.cases c JOIN core.transactions t ON t.transaction_id = ANY(%s)
               AND t.in_main_period AND t.occurred_at <= c.visible_until
           LEFT JOIN core.payment_notes n USING (transaction_id)
           JOIN core.accounts sa ON sa.account_id = t.from_account_id
           JOIN core.entity_profiles sender ON sender.entity_id = sa.entity_id
           JOIN core.accounts ra ON ra.account_id = t.to_account_id
           JOIN core.entity_profiles receiver ON receiver.entity_id = ra.entity_id
           WHERE c.case_id = %s ORDER BY t.occurred_at, t.transaction_id""",
        (sorted(choice.payments), case_id),
    )
    if choice.kind == "customers":
        wanted = choice.accounts
    else:
        ends = {p[side] for p in payments for side in ("from_account_id", "to_account_id")}
        wanted = choice.accounts | ends
    accounts = rows(
        db,
        """SELECT a.account_id, p.display_name AS owner, b.name AS bank, e.kind, p.sector,
               p.turnover_band AS size, p.segment, p.customer_since,
               (SELECT count(*) FROM core.accounts o WHERE o.entity_id = a.entity_id)
                   AS owner_accounts
           FROM core.accounts a JOIN core.banks b USING (bank_id)
           JOIN core.entities e USING (entity_id) JOIN core.entity_profiles p USING (entity_id)
           WHERE a.account_id = ANY(%s) ORDER BY a.account_id""",
        (sorted(wanted),),
    )
    facts = []
    for n in sorted(choice.calls):
        account = calls[n]["inputs"].get("account")
        facts.append(
            FactSet(
                tool=calls[n]["tool"],
                account_id=number(account) if account else None,
                facts=calls[n]["facts"],
            )
        )
    return View(
        kind=choice.kind, why=WHY[choice.kind], payments=[PaymentView(**p) for p in payments],
        accounts=[Customer(**a) for a in accounts], facts=facts,
    )  # fmt: skip


@router.get("/{case_id}/evidence")
def get_evidence(case_id: CaseId, db: Database) -> list[Evidence]:
    """Checked claims, grouped so that each page shows one kind of evidence.

    A shape that the rules found is shown even if no agent wrote about it.
    """
    run_id = find_case(db, case_id)["run_id"]
    calls = read_calls(db, run_id)
    claims = rows(
        db,
        "SELECT * FROM ops.findings WHERE run_id = %s AND verified ORDER BY number",
        (run_id,),
    )
    groups: dict[Kind, tuple[Choice, list[dict[str, Any]]]] = {}
    for call in calls.values():
        if call["tool"] == "find_patterns" and (shape := best_shape(call)):
            choice = from_shape(shape, call["number"])
            groups[choice.kind] = (choice, [])
    choices = [(choose([item["id"] for item in c["evidence"]], calls), c) for c in claims]
    for choice, claim in sorted(choices, key=lambda pair: not pair[0].calls):
        fitting = [
            group
            for group in groups.values()
            if not choice.calls and choice.payments and choice.payments <= group[0].payments
        ]
        same = min(fitting, key=lambda group: len(group[0].payments), default=None)
        together, listed = same or groups.setdefault(choice.kind, (choice, []))
        listed.append(claim)
        if not same:
            together.payments |= choice.payments
            together.accounts |= choice.accounts
            together.calls |= choice.calls
    return [
        Evidence(
            view=draw(db, case_id, groups[kind][0], calls),
            claims=[FindingView(**c) for c in sorted(groups[kind][1], key=lambda c: c["number"])],
            found_by=list(dict.fromkeys(c["agent"] for c in groups[kind][1])) or [RULES],
        )
        for kind in ORDER
        if kind in groups
    ]
