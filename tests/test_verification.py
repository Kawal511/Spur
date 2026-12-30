from dataclasses import replace
from datetime import timedelta

import pytest

import story
from spur.tools.snapshot import Payment, load_snapshot
from spur.tools.toolbox import Toolbox
from spur.verification.claims import ClaimChecker, Draft, LedgerEntry
from spur.verification.numbers import Allowed, unsupported

ACCOUNT = f"A-{story.COLLECTOR}"


def run_tool(toolbox: Toolbox, number: int, name: str, inputs: dict[str, str]) -> LedgerEntry:
    result = toolbox.run(name, inputs)
    return LedgerEntry(
        number=number,
        tool=name,
        inputs=inputs,
        facts=result.facts,
        records=sorted(result.records),
        rows=result.rows,
    )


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
    assert (
        problem(checker, claim, "F2.percent_of_received_sent_on_within_24h", "F2.senders", ACCOUNT)
        is None
    )
    claim = "On 6 September at 03:00 it paid $12,740 to A-200"
    assert problem(checker, claim, f"T-{story.SEND_ON_ID}") is None


@pytest.mark.parametrize(
    ("claim", "evidence", "reason"),
    [
        (
            "It sent on 95% of the money it received",
            "F2.percent_of_received_sent_on_within_24h",
            "95",
        ),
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


def test_a_percentage_cannot_borrow_the_amount_of_one_payment(checker: ClaimChecker) -> None:
    percent = "F2.percent_of_received_sent_on_within_24h"
    right = "It sent on about $12,740 (91%) of the money it received within 24 hours"
    assert problem(checker, right, percent, "F2.about_usd_sent_on_within_24h") is None
    wrong = "It sent on $1,000 (91%) of the money it received within 24 hours"
    assert "same money" in problem(checker, wrong, percent, "T-1")


def test_numbers_stay_with_their_account(
    checker: ClaimChecker, relay_checker: ClaimChecker
) -> None:
    wrong = "A-200 sent on 91% of the money it received"
    assert f"belong to {ACCOUNT}" in problem(
        checker, wrong, "F2.percent_of_received_sent_on_within_24h"
    )
    wrong = f"{ACCOUNT} passed on about $1,000"
    assert "belong to A-1," in problem(relay_checker, wrong, "F1.best_about_usd_out")


@pytest.fixture
def relay_checker(checker: ClaimChecker) -> ClaimChecker:
    """The same case, where A-1 also received $1,010 twenty hours before it paid $1,000."""
    dollars = "US Dollar"
    at = story.START - timedelta(hours=19)
    extra = Payment(900, at, story.SHOP, 1, 1010, dollars, 1010, dollars, "ACH", None)
    data = checker.toolbox.data
    toolbox = Toolbox(replace(data, payments=sorted([*data.payments, extra],
                                                    key=lambda p: p.occurred_at)))  # fmt: skip
    ledger = [
        run_tool(toolbox, 1, "find_relays", {}),
        run_tool(toolbox, 2, "account_history", {"account": ACCOUNT}),
    ]
    return ClaimChecker(ledger, toolbox)


def test_relay_claims(relay_checker: ClaimChecker) -> None:
    hours, out, percent = (
        f"F1.best_{name}" for name in ("hours_between", "about_usd_out", "percent_passed_on")
    )
    claim = "A-1 passed on about $1,000 within 20 hours"
    assert problem(relay_checker, claim, hours, out, "A-1") is None
    claim = "A-1 passed on a similar amount (within 10%) within 72 hours"
    assert problem(relay_checker, claim, hours) is None
    assert "10" in problem(relay_checker, "A-1 passed on 10% of the money", hours)
    assert problem(relay_checker, "A-1 passed on 99% ($1,000)", percent, out) is None
    relay_checker.ledger[3] = run_tool(
        relay_checker.toolbox, 3, "money_trail", {"account": ACCOUNT}
    )
    wrong = "A-1 passed on 99% of the $14,000 it received"
    assert "same money" in problem(relay_checker, wrong, percent, "F3.about_usd_in")


def test_quiet_days_are_checked(relay_checker: ClaimChecker) -> None:
    quiet = "F2.quiet_days_before_alert"
    assert problem(relay_checker, "It had been quiet for 4.2 days", quiet) is None
    assert problem(relay_checker, "It paid again after 4 quiet days", quiet) is None
    assert "9" in problem(relay_checker, "It had been quiet for 9 days", quiet)


@pytest.mark.parametrize(
    ("claim", "evidence", "expected"),
    [
        ("There were 0 payments just under $10,000", ["payments_just_under_10000_usd"], "neutral"),
        ("There were 0 cash payments to it", ["cash_payments", ACCOUNT], "neutral"),
        ("Cash was not used by 14 senders", ["cash_payments", "senders_since"], "suspicious"),
    ],
)
def test_facts_that_say_nothing_are_neutral(
    relay_checker: ClaimChecker, claim: str, evidence: list[str], expected: str
) -> None:
    cited = [item if item == ACCOUNT else f"F2.{item}" for item in evidence]
    draft = Draft(claim=claim, stance="suspicious", evidence=cited, confidence=0.5)
    checked = relay_checker.check(draft)
    assert (checked.problem, checked.draft.stance) == (None, expected)


def test_a_relay_is_never_innocent_and_no_relay_is_neutral(
    checker: ClaimChecker, relay_checker: ClaimChecker
) -> None:
    def stance(used: ClaimChecker, given: str, evidence: str) -> str:
        claim = "The search for relays gave this result"
        return used.check(
            Draft(claim=claim, stance=given, evidence=[evidence], confidence=0.5)
        ).draft.stance

    checker.ledger[3] = run_tool(checker.toolbox, 3, "find_relays", {})
    assert stance(checker, "innocent", "F3.relays") == "neutral"
    assert stance(checker, "suspicious", "F3.relays") == "neutral"
    assert stance(relay_checker, "innocent", "F1.relays") == "neutral"
    assert stance(relay_checker, "suspicious", "F1.relays") == "suspicious"


def test_a_clean_check_is_neutral_and_not_innocent(checker: ClaimChecker) -> None:
    def stance(claim: str, evidence: str) -> str:
        draft = Draft(claim=claim, stance="innocent", evidence=[evidence], confidence=0.5)
        checked = checker.check(draft)
        assert checked.problem is None
        return checked.draft.stance

    checker.ledger[3] = run_tool(checker.toolbox, 3, "check_watchlist", {})
    assert stance("Only one possible match was found", "F3.possible_matches") == "neutral"
    assert stance("The money came from 14 senders", "F2.senders") == "innocent"
    checker.ledger[4] = run_tool(checker.toolbox, 4, "account_history", {"account": ACCOUNT})
    assert stance("It paid three partners before", "F4.payments_out_before") == "innocent"
    assert stance("It had 14 senders since the alert", "F4.senders_since") == "neutral"
    checker.ledger[5] = run_tool(checker.toolbox, 5, "case_overview", {})
    never = "The two sides had no earlier payments"
    assert stance(never, "F5.earlier_payments_between_sides") == "neutral"


def test_special_hyphens_do_not_hide_an_id(checker: ClaimChecker) -> None:
    claim = "The account A\u2011400 received the money"
    assert "No tool returned A-400" in problem(checker, claim, "F2.senders")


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
        ("within 14 hours", ["14"]),
        ("within 7 hours", []),
        ("14% of the money", ["14"]),
        ("a payment of $91.3", ["91.3"]),
        ("between the two accounts", []),
        ("two payments", ["two"]),
        ("early September 2022", []),
        ("early August 2022", ["August 2022"]),
        ("about $10.4M or 0.0104B", []),
        ("exactly 15\u202fpeople", ["15"]),
    ],
)
def test_numbers_in_text(text: str, wrong: list[str]) -> None:
    allowed = Allowed()
    facts = {
        "senders": 14, "sent_percent": 91.3, "about_usd": 10_384_750, "hours_held": 7.0,
        "first_seen": "2022-09-07 10:40", "bank": "Bank #2082",
    }  # fmt: skip
    for name, value in facts.items():
        allowed.add_fact(name, value)
    assert unsupported(text, allowed) == wrong
