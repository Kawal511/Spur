"""Read-only tools for agents. Each returns short rows, named facts and the IDs of its records.

The same tool with the same inputs always gives the same facts, so the verifier can repeat a call
and compare. Results are kept short because free model quotas are small.
"""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from statistics import median
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from spur.tools.names import names_match
from spur.tools.notes import safe_name, safe_note
from spur.tools.patterns import find_relays, find_shapes
from spur.tools.snapshot import Payment, Snapshot

Value = int | float | str
ROWS = 8
PASS_ON_LIMIT = timedelta(hours=24)


class ToolError(ValueError):
    """The request was not allowed or not understood. The text is safe to show to the model."""


class Inputs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoInputs(Inputs):
    pass


AccountId = Annotated[str, Field(pattern=r"^A-\d+$", description="An account ID such as A-123")]


class AccountInputs(Inputs):
    account: AccountId


class PaymentInputs(AccountInputs):
    direction: Literal["in", "out", "both"] = "both"
    order: Literal["newest", "largest"] = "newest"


@dataclass
class ToolResult:
    """Rows are for reading. Facts are the numbers a claim may use. Records are what was shown."""

    facts: dict[str, Value] = field(default_factory=dict)
    rows: dict[str, Any] = field(default_factory=dict)
    records: set[str] = field(default_factory=set)


def when(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M")


def share(part: float, whole: float) -> float:
    return round(100 * part / whole, 1)


class Toolbox:
    """The tools for one case. Accounts outside the case and its direct partners are refused."""

    def __init__(self, snapshot: Snapshot, filter_notes: bool = True) -> None:
        self.data = snapshot
        self.filter_notes = filter_notes
        self.tools: dict[str, tuple[type[Inputs], Callable[[Any], ToolResult], str]] = {
            "account_history": (
                AccountInputs,
                self.account_history,
                "Compare an account's activity before the first alert with its activity since.",
            ),
            "list_payments": (
                PaymentInputs,
                self.list_payments,
                f"List up to {ROWS} payments of one account, the newest or the largest.",
            ),
            "money_trail": (
                AccountInputs,
                self.money_trail,
                "See how much of the money an account received was sent on within 24 hours, how "
                "fast, and to whom.",
            ),
            "find_patterns": (
                NoInputs,
                self.find_patterns,
                "Look for network shapes around the alerts, such as fan-in, chains and cycles.",
            ),
            "find_relays": (
                NoInputs,
                self.find_relays,
                "Look for accounts that received money and sent on a similar amount within 72 "
                "hours, where at least one of the two payments is an alert.",
            ),
            "customer_profile": (
                AccountInputs,
                self.customer_profile,
                "Get the owner's type, sector, size and age as a customer.",
            ),
            "check_watchlist": (
                NoInputs,
                self.check_watchlist,
                "Compare the owners of the case's accounts with the watchlist.",
            ),
        }

    def definitions(self) -> list[dict[str, Any]]:
        """Describe the tools in the form that chat models expect."""
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": inputs.model_json_schema(),
                },
            }
            for name, (inputs, _, description) in self.tools.items()
        ]

    def run(self, name: str, inputs: dict[str, Any]) -> ToolResult:
        if name == "case_overview":
            return self.case_overview()
        if name not in self.tools:
            raise ToolError(f"There is no tool called {name[:40]}")
        schema, tool, _ = self.tools[name]
        try:
            return tool(schema.model_validate(inputs))
        except ValidationError as error:
            first = error.errors()[0]
            place = ".".join(str(part) for part in first["loc"])
            raise ToolError(f"Wrong input for {name}: {place}: {first['msg']}") from None

    def account(self, text: str) -> int:
        number = int(text.removeprefix("A-"))
        if number not in self.data.accounts:
            raise ToolError(f"{text} is outside this case. Use an account you have already seen.")
        return number

    def row(self, p: Payment, result: ToolResult) -> dict[str, Any]:
        """Show one payment, and record that its details were really returned."""
        ids = f"T-{p.transaction_id}", f"A-{p.from_account_id}", f"A-{p.to_account_id}"
        result.records.update(ids)
        shown: dict[str, Any] = {
            "id": ids[0], "at": when(p.occurred_at), "from": ids[1], "to": ids[2],
            "paid": f"{p.paid:,.2f} {p.paid_currency}", "about_usd": round(p.usd),
            "type": self.clean(p.payment_format),
        }  # fmt: skip
        if p.received_currency != p.paid_currency:
            shown["received"] = f"{p.received:,.2f} {p.received_currency}"
        if p.transaction_id in self.data.alerts:
            shown["alert"] = True
        if p.note:
            shown["note_untrusted"] = safe_note(p.note)[0] if self.filter_notes else p.note
        return shown

    def clean(self, text: str) -> str:
        """Names and details come from outside, so they may try to instruct the model too."""
        return safe_name(text)[0] if self.filter_notes else text

    def flagged(self) -> list[Payment]:
        return [p for p in self.data.payments if p.transaction_id in self.data.alerts]

    def case_overview(self) -> ToolResult:
        """Always the first entry in the ledger, so every run starts from the same information."""
        flagged = self.flagged()
        scores = [alert.score for alert in self.data.alerts.values()]
        result = ToolResult()
        if not flagged:
            raise ToolError("This case has no visible alerts")
        result.facts = {
            "alerts": len(flagged),
            "accounts": len(self.data.members),
            "highest_risk_percent": share(max(scores), 1),
            "lowest_risk_percent": share(min(scores), 1),
            "alerted_about_usd": round(sum(p.usd for p in flagged)),
            "first_alert": when(flagged[0].occurred_at),
            "last_alert": when(flagged[-1].occurred_at),
            "data_visible_until": when(self.data.visible_until),
        }
        top = sorted(flagged, key=lambda p: -self.data.alerts[p.transaction_id].score)[:ROWS]
        result.facts["earlier_payments_between_sides"] = self.earlier_between_sides(top[0])
        rows = []
        for p in top:
            alert = self.data.alerts[p.transaction_id]
            reasons = [reason["text"] for reason in alert.reasons]
            rows.append(
                self.row(p, result) | {"risk_percent": share(alert.score, 1), "reasons": reasons}
            )
        accounts = sorted(self.data.members)
        result.records.update(f"A-{account}" for account in accounts)
        result.rows = {"highest_alerts": rows, "case_accounts": [f"A-{a}" for a in accounts]}
        return result

    def earlier_between_sides(self, alert: Payment) -> int:
        """Payments either way between the two accounts before this one, without other alerts."""
        sides = {alert.from_account_id, alert.to_account_id}
        return sum(
            {p.from_account_id, p.to_account_id} == sides
            and p.occurred_at < alert.occurred_at
            and p.transaction_id not in self.data.alerts
            for p in self.data.payments
        )

    def account_history(self, inputs: AccountInputs) -> ToolResult:
        account = self.account(inputs.account)
        payments = self.data.of(account)
        real = [p for p in payments if p.from_account_id != p.to_account_id]
        start = self.data.first_alert_at
        facts: dict[str, Value] = {"payments_to_itself": len(payments) - len(real)}
        partners: dict[str, set[int]] = {}
        for period in ("before", "since"):
            part = [p for p in real if (p.occurred_at < start) == (period == "before")]
            incoming = [p for p in part if p.to_account_id == account]
            outgoing = [p for p in part if p.from_account_id == account]
            facts |= {
                f"payments_in_{period}": len(incoming),
                f"payments_out_{period}": len(outgoing),
                f"senders_{period}": len({p.from_account_id for p in incoming}),
                f"receivers_{period}": len({p.to_account_id for p in outgoing}),
                f"about_usd_in_{period}": round(sum(p.usd for p in incoming)),
                f"about_usd_out_{period}": round(sum(p.usd for p in outgoing)),
            }
            sides = {p.from_account_id for p in incoming} | {p.to_account_id for p in outgoing}
            partners[period] = sides
            if part:
                facts[f"typical_payment_usd_{period}"] = round(median(p.usd for p in part))
        facts["new_partners_since"] = len(partners["since"] - partners["before"])
        facts["cash_payments"] = sum(p.payment_format == "Cash" for p in real)
        facts["payments_just_under_10000_usd"] = sum(
            9_000 <= round(p.usd, 2) < 10_000 for p in real
        )
        if (quiet := self.quiet_days(account, real)) is not None:
            facts["quiet_days_before_alert"] = quiet
        if payments:
            facts["first_seen"] = when(payments[0].occurred_at)
        result = ToolResult(facts, records={inputs.account})
        result.rows["note"] = "'Before' and 'since' mean before and since the first alert."
        if account not in self.data.members:
            result.rows["note"] = (
                "This is a partner account, so only payments near the alerts are visible."
            )
        return result

    def quiet_days(self, account: int, payments: list[Payment]) -> float | None:
        """Days between the account's first flagged payment out and the payment out before it."""
        sent = [p for p in payments if p.from_account_id == account]
        flagged = [i for i, p in enumerate(sent) if p.transaction_id in self.data.alerts]
        if account not in self.data.members or not flagged or flagged[0] == 0:
            return None
        gap = sent[flagged[0]].occurred_at - sent[flagged[0] - 1].occurred_at
        return round(gap.total_seconds() / 86_400, 1)

    def list_payments(self, inputs: PaymentInputs) -> ToolResult:
        account = self.account(inputs.account)
        payments = [
            p
            for p in self.data.of(account)
            if (inputs.direction != "in" or p.to_account_id == account)
            and (inputs.direction != "out" or p.from_account_id == account)
        ]
        newest = payments[::-1]
        chosen = newest if inputs.order == "newest" else sorted(newest, key=lambda p: -p.usd)
        result = ToolResult({"matching_payments": len(payments)}, records={inputs.account})
        result.rows["payments"] = [self.row(p, result) for p in chosen[:ROWS]]
        return result

    def money_trail(self, inputs: AccountInputs) -> ToolResult:
        """Match each payment out with the oldest money received in the 24 hours before it."""
        account = self.account(inputs.account)
        incoming = [p for p in self.data.recent if p.to_account_id == account]
        outgoing = [p for p in self.data.recent if p.from_account_id == account]
        waiting: deque[list[Any]] = deque()
        moved: list[tuple[float, float]] = []
        passing: dict[int, float] = {}
        for p in [q for q in self.data.recent if account in (q.from_account_id, q.to_account_id)]:
            if p.to_account_id == account:
                waiting.append([p.occurred_at, p.usd])
                continue
            left = p.usd
            while waiting and p.occurred_at - waiting[0][0] > PASS_ON_LIMIT:
                waiting.popleft()
            while waiting and left > 0.005:
                part = min(left, waiting[0][1])
                hours = (p.occurred_at - waiting[0][0]).total_seconds() / 3600
                moved.append((hours, part))
                passing[p.transaction_id] = passing.get(p.transaction_id, 0) + part
                left -= part
                waiting[0][1] -= part
                if waiting[0][1] <= 0.005:
                    waiting.popleft()
        received = sum(p.usd for p in incoming)
        sent_on = sum(part for _, part in moved)
        facts: dict[str, Value] = {
            "senders": len({p.from_account_id for p in incoming}),
            "receivers": len({p.to_account_id for p in outgoing}),
            "about_usd_in": round(received),
            "about_usd_out": round(sum(p.usd for p in outgoing)),
            "about_usd_sent_on_within_24h": round(sent_on),
        }
        if received:
            facts["percent_of_received_sent_on_within_24h"] = share(sent_on, received)
        if sent_on:
            facts["average_hours_held"] = round(sum(h * part for h, part in moved) / sent_on, 1)
        result = ToolResult(facts, records={inputs.account})
        largest_in = sorted(incoming, key=lambda p: -p.usd)[: ROWS // 2]
        onward = [p for p in outgoing if p.transaction_id in passing]
        largest_on = sorted(onward, key=lambda p: -passing[p.transaction_id])[: ROWS // 2]
        result.rows = {
            "largest_in": [self.row(p, result) for p in largest_in],
            "largest_sent_on": [
                self.row(p, result) | {"about_usd_from_money_in": round(passing[p.transaction_id])}
                for p in largest_on
            ],
            "note": "Covers the 72 hours before the first alert and the time since. Only part of a "
            "payment may be money that came in shortly before it.",
        }
        return result

    def find_patterns(self, _: NoInputs) -> ToolResult:
        shapes = find_shapes(
            [p for p in self.flagged() if p.from_account_id != p.to_account_id],
            self.data.recent,
            set(self.data.members),
        )
        result = ToolResult({"shapes_found": len(shapes)})
        found = []
        for shape in shapes:
            name = shape.name.replace("-", "_")
            result.facts[f"{name}_size"] = shape.size
            result.records.update(f"T-{p.transaction_id}" for p in shape.payments)
            result.records.add(f"A-{shape.account}")
            found.append({
                "shape": shape.name, "centre": f"A-{shape.account}", "size": shape.size,
                "payments": [f"T-{p.transaction_id}" for p in shape.payments[:ROWS]],
            })  # fmt: skip
        result.rows = {
            "shapes": found,
            "note": "Normal business can also make these shapes. A shape alone proves nothing.",
        }
        return result

    def find_relays(self, _: NoInputs) -> ToolResult:
        relays = find_relays(self.data.recent, set(self.data.alerts))
        result = ToolResult({"relays": len(relays)})
        if relays:
            best = relays[0]
            result.facts |= {
                "best_through": f"A-{best.incoming.to_account_id}",
                "best_hours_between": best.hours,
                "best_percent_passed_on": share(best.outgoing.usd, best.incoming.usd),
                "best_about_usd_in": round(best.incoming.usd),
                "best_about_usd_out": round(best.outgoing.usd),
            }
        result.rows = {
            "relays": [
                {
                    "through": f"A-{relay.incoming.to_account_id}",
                    "in": self.row(relay.incoming, result),
                    "out": self.row(relay.outgoing, result),
                    "hours_between": relay.hours,
                }
                for relay in relays[: ROWS // 2]
            ],
            "note": "The best match is first. Covers up to 72 hours between the payments and a "
            "difference of up to 10%. Normal businesses also pass money on.",
        }
        return result

    def customer_profile(self, inputs: AccountInputs) -> ToolResult:
        account = self.data.accounts[self.account(inputs.account)]
        facts: dict[str, Value] = {
            "owner": self.clean(account.display_name),
            "owner_type": self.clean(account.kind),
            "sector": self.clean(account.sector),
            "size_band": account.turnover_band,
            "segment": self.clean(account.segment),
            "customer_since": str(account.customer_since or "unknown"),
            "accounts_of_owner": account.owner_accounts,
            "bank": self.clean(account.bank),
        }
        return ToolResult(facts, records={inputs.account})

    def check_watchlist(self, _: NoInputs) -> ToolResult:
        """A possible match needs a similar name, and the same birth year where both are known."""
        owners = {self.data.accounts[a].entity_id: self.data.accounts[a] for a in self.data.members}
        result = ToolResult()
        matches = []
        for account in owners.values():
            for entry in self.data.watchlist:
                years = {entry.birth_year, account.principal_birth_year} - {None}
                if len(years) < 2 and names_match(entry.full_name, account.principal_name):
                    ids = f"W-{entry.watchlist_id}", f"A-{account.account_id}"
                    result.records.update(ids)
                    matches.append({
                        "watchlist": ids[0], "account": ids[1],
                        "listed_as": self.clean(entry.full_name),
                        "customer": self.clean(account.principal_name),
                        "birth_year": entry.birth_year or "unknown",
                        "reason": self.clean(entry.reason),
                    })  # fmt: skip
        result.facts = {"owners_checked": len(owners), "possible_matches": len(matches)}
        result.records.update(f"A-{a}" for a in self.data.members)
        result.rows = {
            "matches": matches,
            "note": "A match is a lead for review, never proof of identity.",
        }
        return result
