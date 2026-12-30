import pytest

import story
from spur.agents.single import run_tool
from spur.tools.snapshot import load_snapshot
from spur.tools.toolbox import Toolbox
from spur.verification.claims import ClaimChecker, Draft
from spur.verification.numbers import Allowed, unsupported

ACCOUNT = f"A-{story.COLLECTOR}"


@pytest.fixture
def checker(story_db: str) -> ClaimChecker:
    toolbox = Toolbox(load_snapshot(story.CASE, db_name=story_db))
    ledger = [
        run_tool(toolbox, 1, "case_overview", {}),
        run_tool(toolbox, 2, "money_trail", {"account": ACCOUNT}),
    ]
    return ClaimChecker(ledger, toolbox)


def problem(checker: ClaimChecker, claim: str, *evidence: str) -> str | None:
    draft = Draft(claim=claim, stance="suspicious", evidence=list(evidence), confidence=0.5)
    return checker.check(draft).problem


def test_true_claims_pass(checker: ClaimChecker) -> None:
    claim = f"{ACCOUNT} sent on 91% of the money from 14 senders within 24 hours"
    assert problem(checker, claim, "F2.sent_on_percent", "F2.senders", ACCOUNT) is None
    claim = "On 6 September at 03:00 it paid $12,740 to A-200"
    assert problem(checker, claim, f"T-{story.SEND_ON_ID}") is None


@pytest.mark.parametrize(
    ("claim", "evidence", "reason"),
    [
        ("It sent on 95% of the money it received", "F2.sent_on_percent", "95"),
        ("The money came from 14 senders", "F2.receivers", "14"),
        ("The money came from fifteen senders", "F2.senders", "fifteen"),
        ("The money left on 7 September", "T-50", "7 September"),
        ("The account has many senders", "F2.made_up", "No tool returned"),
        ("The account has many senders", "F9.senders", "No tool returned"),
        ("This payment is suspicious", "T-999999", "No tool returned"),
        ("This payment is suspicious", f"T-{story.STRANGER_ID}", "No tool returned"),
        ("The account A-400 received the money", "F2.senders", "No tool returned A-400"),
        ("The account is on a list", "W-1", "No tool returned"),
        ("The evidence is a sentence", "trust me", "No tool returned"),
    ],
)
def test_false_claims_are_caught(
    checker: ClaimChecker, claim: str, evidence: str, reason: str
) -> None:
    assert reason in (problem(checker, claim, evidence) or "")


def test_a_changed_ledger_is_noticed(checker: ClaimChecker) -> None:
    checker.ledger[2].facts["senders"] = 99
    assert "different value" in problem(checker, "There were 99 senders", "F2.senders")
    checker.returned.add("T-999999")
    assert "does not exist" in problem(checker, "This payment is suspicious", "T-999999")


@pytest.mark.parametrize(
    ("text", "wrong"),
    [
        ("about 10.4 million left", []),
        ("about 11 million left", ["11 million"]),
        ("exactly 14 people", []),
        ("exactly 15 people", ["15"]),
        ("91.3% or 91%", []),
        ("on Sept 7 at 10:40", []),
        ("on 2022-09-08", ["2022-09-08"]),
        ("the bank called Bank #2082", []),
        ("T-555 and F1.x have IDs, not amounts", []),
    ],
)
def test_numbers_in_text(text: str, wrong: list[str]) -> None:
    allowed = Allowed()
    for value in (14, 91.3, 10_384_750, "2022-09-07 10:40", "Bank #2082"):
        allowed.add_value(value)
    assert unsupported(text, allowed) == wrong
