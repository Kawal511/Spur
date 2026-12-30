"""Give each case a name, a pattern and one key fact, with fixed rules and no AI.

The rules are the ones that the agents' tools use. They read the case as the restricted agent role,
so they never see a label.
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from spur.db.connection import connect
from spur.tools.patterns import Shape, find_relays, find_shapes
from spur.tools.snapshot import Snapshot, load_snapshot

Pattern = Literal["split", "back", "collected", "spread", "passed", "none"]
WORKERS = 4


@dataclass(frozen=True)
class Facts:
    pattern: Pattern
    name: str
    key_fact: str
    flagged: int
    flagged_usd: int
    size: int | None = None
    hours: float | None = None


def describe(case: Snapshot) -> Facts:
    """Use the most telling shape. A loop says more than a fan, and a fan more than a relay."""
    flagged = [p for p in case.payments if p.transaction_id in case.alerts]
    shapes: dict[str, Shape] = {
        shape.name: shape for shape in find_shapes(flagged, case.recent, set(case.members))
    }
    highest = max(flagged, key=lambda p: case.alerts[p.transaction_id].score)
    relays = find_relays(case.recent, set(case.alerts))

    def facts(
        pattern: Pattern, account: int, text: str, size: int | None = None,
        hours: float | None = None,
    ) -> Facts:  # fmt: skip
        owner = case.accounts[account].display_name
        usd = round(sum(p.usd for p in flagged))
        return Facts(pattern, owner, text, len(flagged), usd, size, hours)

    if loop := shapes.get("cycle"):
        text = f"The money came back after {loop.size} payments"
        return facts("back", highest.from_account_id, text, loop.size)
    if split := shapes.get("scatter-gather"):
        size = middle_accounts(case, split)
        text = f"Split over {size} accounts, then joined again"
        return facts("split", split.account, text, size)
    if fan := shapes.get("fan-in") or shapes.get("gather-scatter"):
        return facts("collected", fan.account, f"{fan.size} senders, 1 receiver", fan.size)
    if fan := shapes.get("fan-out"):
        return facts("spread", fan.account, f"1 sender, {fan.size} receivers", fan.size)
    if relays:
        best = relays[0]
        text = f"Held the money for {best.hours} hours"
        return facts("passed", best.incoming.to_account_id, text, 2, best.hours)
    if chain := shapes.get("chain"):
        return facts("passed", chain.account, f"A chain of {chain.size} payments", chain.size)
    reason = case.alerts[highest.transaction_id].reasons[0]["text"]
    return facts("none", highest.from_account_id, reason)


def middle_accounts(case: Snapshot, split: Shape) -> int:
    """Count every account between the first and the last one, also if a payment was not flagged."""
    first, last = split.account, split.payments[1].to_account_id
    began: dict[int, datetime] = {}
    middles = set()
    for p in case.recent:
        if p.from_account_id == first:
            began.setdefault(p.to_account_id, p.occurred_at)
        elif p.to_account_id == last and p.from_account_id in began:
            middles.add(p.from_account_id)
    return len(middles & case.members)


def describe_all(db_name: str | None = None) -> int:
    """Describe every case that has no facts yet. Safe to run again after a stop."""
    with connect("app", db_name) as conn:
        waiting = [
            row[0]
            for row in conn.execute(
                """SELECT case_id FROM ops.cases c WHERE NOT EXISTS (
                       SELECT 1 FROM ops.case_facts f WHERE f.case_id = c.case_id)
                   ORDER BY case_id"""
            )
        ]
    with ThreadPoolExecutor(WORKERS) as pool, connect("app", db_name, autocommit=True) as conn:
        found = pool.map(lambda case_id: describe(load_snapshot(case_id, db_name=db_name)), waiting)
        for case_id, f in zip(waiting, found, strict=True):
            conn.execute(
                """INSERT INTO ops.case_facts
                       (case_id, pattern, name, key_fact, flagged, flagged_usd, size, hours)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (case_id, f.pattern, f.name, f.key_fact, f.flagged, f.flagged_usd, f.size, f.hours),
            )
    return len(waiting)


if __name__ == "__main__":
    print(f"{describe_all(sys.argv[1] if len(sys.argv) > 1 else None)} cases described")
