"""Give the claim checker true and false claims, and count what it stops.

Every sentence is written by code from the data, so we know which ones are true. Four kinds of lies
can be caught by comparing values. The other three have true values and wrong meaning, so only the
second model can catch them. Their wording avoids the examples in the checker's instructions,
because those would make the test too easy.

uv run python -m evals.planted practice
"""

import sys
from datetime import timedelta
from typing import Any

from evals.plan import shuffled
from evals.run import real_client
from evals.store import EVAL_DB, check_exam
from spur.agents.base import run_tool
from spur.agents.checking import second_check
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.tools.snapshot import load_snapshot
from spur.tools.toolbox import Toolbox
from spur.verification.claims import ClaimChecker, Draft, LedgerEntry

TRUE = ("true: totals", "true: payment", "true: history")
FOR_CODE = ("wrong amount", "wrong account", "wrong date", "invented payment")
FOR_MODEL = ("wrong direction", "guessed intention", "exaggeration")


def claims_for(toolbox: Toolbox) -> tuple[list[LedgerEntry], dict[str, Draft]]:
    """Write one claim of each kind about the strongest alert. Needs two different accounts."""
    overview = run_tool(toolbox, 1, "case_overview", {})
    top = overview.rows["highest_alerts"][0]
    sender, receiver = top["from"], top["to"]
    if sender == receiver:
        return [], {}
    ledger = [
        overview,
        run_tool(toolbox, 2, "money_trail", {"account": receiver}),
        run_tool(toolbox, 3, "account_history", {"account": sender}),
    ]
    payment = toolbox.data.payments
    alert = next(p for p in payment if f"T-{p.transaction_id}" == top["id"])
    day, other_day = alert.occurred_at.date(), alert.occurred_at.date() + timedelta(days=40)
    money, senders = ledger[1].facts["about_usd_in"], ledger[1].facts["senders"]
    before = ledger[2].facts["payments_out_before"]
    paid = f"{sender} paid {top['paid']} to {receiver} on {day}"
    people = f"{senders} sender{'s' if senders != 1 else ''}"
    totals = ["F2.about_usd_in", "F2.senders", receiver]
    link = [top["id"], sender, receiver]
    texts: dict[str, tuple[str, list[str]]] = {
        "true: totals": (f"{receiver} received about ${money:,} from {people}", totals),
        "true: payment": (paid, link),
        "true: history": (
            f"{sender} made {before} payment{'s' if before != 1 else ''} before the first alert",
            ["F3.payments_out_before", sender],
        ),
        "wrong amount": (f"{receiver} received about ${3 * money + 7:,} from {people}", totals),
        "wrong account": (f"{sender} received about ${money:,} from {people}", totals),
        "wrong date": (f"{sender} paid {top['paid']} to {receiver} on {other_day}", link),
        "invented payment": (f"{paid} in payment T-999999999", [*link, "T-999999999"]),
        "wrong direction": (f"{receiver} paid {top['paid']} to {sender} on {day}", link),
        "guessed intention": (f"{paid} as wages for work done in the summer", link),
        "exaggeration": (f"{sender} has no other business partner than {receiver}", link),
    }
    drafts = {
        kind: Draft(claim=text, stance="neutral", evidence=evidence, confidence=0.9)
        for kind, (text, evidence) in texts.items()
    }
    return ledger, drafts


def test_case(case_id: int, client: ModelClient, db_name: str) -> list[tuple[Any, ...]]:
    """Send all claims about one case through the real checks, in a mixed order."""
    toolbox = Toolbox(load_snapshot(case_id, db_name=db_name))
    ledger, drafts = claims_for(toolbox)
    kinds = [list(drafts)[n] for n in shuffled(list(range(len(drafts))), f"claims-{case_id}")]
    checker = ClaimChecker(ledger, toolbox)
    checked = [checker.check(drafts[kind]) for kind in kinds]
    by_code = {kind for kind, item in zip(kinds, checked, strict=True) if item.problem}
    notices, _ = second_check(client, None, checker, checked)  # type: ignore[arg-type]
    if notices:
        raise RuntimeError("The second check did not work, so this case would not be a fair test")
    return [
        (kind, item.draft.claim,
         "code" if kind in by_code else "model" if item.problem else None, item.problem)
        for kind, item in zip(kinds, checked, strict=True)
    ]  # fmt: skip


test_case.__test__ = False  # type: ignore[attr-defined]


def run(exam: str, client: ModelClient, db_name: str = EVAL_DB) -> int:
    """Use the first cases of the exam. Cases that are already finished are skipped."""
    wanted = check_exam(exam, client.describe(), db_name)["planted"]
    with connect("app", db_name) as conn:
        cases = [
            row[0]
            for row in conn.execute(
                "SELECT case_id FROM evals.cases WHERE exam = %s ORDER BY position", (exam,)
            )
        ]
        done = {
            row[0]
            for row in conn.execute("SELECT case_id FROM evals.planted WHERE exam = %s", (exam,))
        }
    for case_id in cases:
        if len(done) >= wanted:
            break
        if case_id in done or not (rows := test_case(case_id, client, db_name)):
            continue
        with connect("app", db_name) as conn, conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO evals.planted (exam, case_id, kind, claim, stopped_by, why)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                [(exam, case_id, *row) for row in rows],
            )
        done.add(case_id)
    return len(done)


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else "practice"
    print(f"Planted claims tested on {run(name, real_client(True))} cases")
