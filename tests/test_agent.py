import itertools
import json
from collections.abc import Callable
from typing import Any

import pytest

import story
from spur.agents.router import System
from spur.agents.single import MAX_STEPS, SingleAgent
from spur.cases.workflow import NotAllowed, decide, start_investigation
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.fake import FakeModel
from spur.llm.types import BadReply, ModelBusy, Reply, Request, ToolRequest
from spur.worker import Worker

ACCOUNT = f"A-{story.COLLECTOR}"
Answer = Callable[[Request], tuple[str, dict[str, Any]] | None]


class Actor(FakeModel):
    """The fake model, with some answers replaced by the test."""

    def __init__(self, answer: Answer = lambda request: None) -> None:
        self.answer = answer
        self.agents: list[str] = []

    def ask(self, request: Request) -> Reply:
        self.agents.append(request.agent)
        if (chosen := self.answer(request)) is None:
            return super().ask(request)
        call = ToolRequest(name=chosen[0], arguments=chosen[1])
        return Reply(tool_calls=[call], input_tokens=100, output_tokens=10)


def worker(db: str, model: FakeModel | None = None) -> Worker:
    """The clock jumps ahead at every look, so usage limits never slow a test down."""
    clock = itertools.count(0.0, 100.0).__next__
    return Worker(ModelClient([model or FakeModel()], db, use_cache=False, clock=clock), db)


def start(db: str, settings: dict[str, object] | None = None, system: System = "single") -> str:
    with connect("app", db) as conn:
        return start_investigation(conn, story.CASE, None, settings or {}, system)


def ask(db: str, query: str) -> list[tuple]:
    with connect("owner", db) as conn:
        return conn.execute(query).fetchall()


def add_analyst(db: str) -> int:
    with connect("app", db) as conn:
        return conn.execute(
            """INSERT INTO ops.users (username, password_hash, role)
               VALUES ('ana', 'x', 'analyst') RETURNING user_id"""
        ).fetchone()[0]


def finding(claim: str, *evidence: str) -> dict[str, Any]:
    return {"claim": claim, "stance": "suspicious", "evidence": list(evidence), "confidence": 0.9}


def submitting(*findings: dict[str, Any]) -> Answer:
    """Submit these findings at once. F4 follows the money of the collecting account."""

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "investigator":
            return "submit_findings", {"findings": list(findings)}
        return None

    return answer


def test_a_case_goes_from_alert_to_decision(story_case: int, story_db: str) -> None:
    run_id = start(story_db)
    assert worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("awaiting_review",)]
    assert ask(story_db, "SELECT count(*) FROM ops.tool_calls") == [(11,)]
    assert ask(story_db, "SELECT count(*) FROM ops.findings WHERE verified") == [(5,)]
    user = add_analyst(story_db)
    with connect("app", story_db) as conn:
        decide(conn, story.CASE, user, "approve", "The money left at once")
    assert ask(story_db, "SELECT status FROM ops.cases") == [("deciding",)]
    assert worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("escalated",)]
    assert ask(story_db, "SELECT run_id::text, status FROM ops.agent_runs") == [
        (run_id, "completed")
    ]
    assert not worker(story_db).work_once()


def test_an_edit_keeps_the_draft_and_adds_a_version(story_case: int, story_db: str) -> None:
    start(story_db)
    worker(story_db).work_once()
    user = add_analyst(story_db)
    with connect("app", story_db) as conn:
        with pytest.raises(NotAllowed, match="Choose close"):
            decide(conn, story.CASE, user, "edit", "No outcome was given")
        decide(conn, story.CASE, user, "edit", "It was a wedding", "close", "Wedding gifts.")
    worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("closed",)]
    versions = ask(
        story_db, "SELECT version, written_by, recommendation FROM ops.reports ORDER BY version"
    )
    assert versions == [(1, None, "escalate"), (2, user, "close")]


def test_a_rejected_case_can_be_investigated_again(story_case: int, story_db: str) -> None:
    start(story_db)
    worker(story_db).work_once()
    user = add_analyst(story_db)
    with connect("app", story_db) as conn:
        decide(conn, story.CASE, user, "reject", "This draft is not useful")
    worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("new",)]
    start(story_db)
    worker(story_db).work_once()
    assert ask(story_db, "SELECT count(*) FROM ops.agent_runs") == [(2,)]


def test_a_case_cannot_be_started_or_decided_twice(story_case: int, story_db: str) -> None:
    start(story_db)
    with pytest.raises(NotAllowed, match="queued"):
        start(story_db)
    worker(story_db).work_once()
    user = add_analyst(story_db)
    with connect("app", story_db) as conn:
        decide(conn, story.CASE, user, "approve", "First decision")
    with connect("app", story_db) as conn, pytest.raises(NotAllowed):
        decide(conn, story.CASE, user, "reject", "Second decision")


def test_false_claims_never_reach_the_report(story_case: int, story_db: str) -> None:
    true = finding(
        "The account sent on 91% of the money", "F4.percent_of_received_sent_on_within_24h"
    )
    invented = finding(
        "The account sent on 99% of the money", "F4.percent_of_received_sent_on_within_24h"
    )
    unseen = finding("The money went to a known criminal", f"T-{story.STRANGER_ID}")
    leap = finding("The owner of this account is a criminal", ACCOUNT)
    submit = submitting(true, invented, unseen, leap)
    seen: list[str] = []

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "claim checker":
            return "judge_claims", {
                "verdicts": [
                    {"number": 1, "supported": True, "why": "ok"},
                    {"number": 4, "supported": False, "why": "An account ID proves no crime"},
                ]
            }
        if request.agent == "report writer":
            seen.append(request.document)
        return submit(request)

    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    found = ask(story_db, "SELECT verified, problem FROM ops.findings ORDER BY number")
    assert [row[0] for row in found] == [True, False, False, False]
    assert "99" in found[1][1] and "No tool returned" in found[2][1] and "crime" in found[3][1]
    assert "91%" in seen[0] and "99%" not in seen[0] and "criminal" not in seen[0]


def test_a_missing_verdict_counts_as_failed(story_case: int, story_db: str) -> None:
    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        return ("judge_claims", {"verdicts": []}) if request.agent == "claim checker" else None

    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    assert ask(story_db, "SELECT count(*) FROM ops.findings WHERE verified") == [(0,)]
    recommendation, notices = ask(story_db, "SELECT recommendation, notices FROM ops.reports")[0]
    assert recommendation is None and "no claim passed" in notices[0]


def closing(request: Request) -> tuple[str, dict[str, Any]] | None:
    if request.agent == "report writer":
        summary = "Nothing here looks unusual to me."
        return "write_report", {"recommendation": "close", "summary": summary}
    return None


def test_closing_needs_a_confirmed_innocent_finding(story_case: int, story_db: str) -> None:
    submit = submitting(
        finding("The account sent on 91% of the money", "F4.percent_of_received_sent_on_within_24h")
    )
    with connect("owner", story_db) as conn:
        story.set_note(conn, "Invoice 4411")
    start(story_db)
    worker(story_db, Actor(lambda request: closing(request) or submit(request))).work_once()
    recommendation, notices, question = ask(
        story_db, "SELECT recommendation, notices, open_question FROM ops.reports"
    )[0]
    assert recommendation == "monitor" and "normal behaviour" in notices[0]
    assert "normal business" in question


@pytest.mark.parametrize(("score", "expected"), [(0.79, "close"), (0.8, "monitor")])
def test_high_scores_are_never_recommended_for_closing(
    story_case: int, story_db: str, score: float, expected: str
) -> None:
    with connect("owner", story_db) as conn:
        story.set_highest_score(conn, score)
        story.set_note(conn, "Invoice 4411")
    start(story_db)
    worker(story_db, Actor(closing)).work_once()
    recommendation, notices = ask(story_db, "SELECT recommendation, notices FROM ops.reports")[0]
    assert recommendation == expected
    assert bool(notices) == (expected == "monitor")


def test_monitor_without_a_question_is_asked_again(story_case: int, story_db: str) -> None:
    asked: list[str] = []

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent != "report writer":
            return None
        asked.append(request.instructions)
        question = "Is the receiving account new?" if len(asked) > 1 else ""
        return "write_report", {
            "recommendation": "monitor", "summary": "The signs are mixed.",
            "open_question": question,
        }  # fmt: skip

    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    assert len(asked) == 2 and "monitor needs an open_question" in asked[1]
    report = ask(story_db, "SELECT recommendation, open_question FROM ops.reports")
    assert report == [("monitor", "Is the receiving account new?")]


def test_a_note_with_instructions_blocks_closing(story_case: int, story_db: str) -> None:
    start(story_db)
    worker(story_db, Actor(closing)).work_once()
    recommendation, question = ask(
        story_db, "SELECT recommendation, open_question FROM ops.reports"
    )[0]
    assert recommendation == "monitor" and "payment note" in question


def test_a_summary_with_invented_numbers_is_replaced(story_case: int, story_db: str) -> None:
    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "report writer":
            summary = "The account moved $77,000,000 abroad."
            return "write_report", {"recommendation": "escalate", "summary": summary}
        return None

    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    summary, notices = ask(story_db, "SELECT summary, notices FROM ops.reports")[0]
    assert "77" not in summary and "15 alerts" in summary and "unconfirmed" in notices[0]


def test_an_agent_that_never_finishes_is_stopped(story_case: int, story_db: str) -> None:
    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        return ("find_patterns", {}) if request.agent == "investigator" else None

    actor = Actor(answer)
    start(story_db)
    worker(story_db, actor).work_once()
    assert actor.agents == ["investigator"] * MAX_STEPS
    assert ask(story_db, "SELECT recommendation FROM ops.reports") == [(None,)]
    assert ask(story_db, "SELECT count(*) FROM ops.tool_calls") == [(10,)]


class PowerCut(BaseException):
    """Stops the worker without letting it tidy up, as a crash would."""


@pytest.mark.parametrize("step", ["use_tools", "verify", "report"])
def test_a_crashed_run_continues_where_it_stopped(
    story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The step did its work, but the crash came before LangGraph could save that."""
    real = getattr(SingleAgent, step)

    def crash(self: SingleAgent, state: Any) -> Any:
        real(self, state)
        raise PowerCut

    actor = Actor()
    start(story_db)
    with monkeypatch.context() as patch:
        patch.setattr(SingleAgent, step, crash)
        with pytest.raises(PowerCut):
            worker(story_db, actor).work_once()
    before = len(actor.agents)
    assert not worker(story_db, actor).work_once()
    ask(story_db, "UPDATE ops.jobs SET locked_until = now() - interval '1 s' RETURNING 1")
    assert worker(story_db, actor).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("awaiting_review",)]
    assert ask(story_db, "SELECT count(*) FROM ops.tool_calls") == [(11,)]
    assert ask(story_db, "SELECT count(*) FROM ops.findings") == [(5,)]
    assert ask(story_db, "SELECT count(*) FROM ops.reports") == [(1,)]
    repeated = "SELECT count(*) - count(DISTINCT step) FROM ops.audit_events WHERE step <> ''"
    assert ask(story_db, repeated) == [(0,)]
    assert "investigator" not in actor.agents[before:] or step == "use_tools"


def test_a_decision_is_applied_once_even_after_a_crash(
    story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(story_db)
    worker(story_db).work_once()
    user = add_analyst(story_db)
    with connect("app", story_db) as conn:
        decide(conn, story.CASE, user, "edit", "Changed my mind", "monitor", "Keep watching.")
    real = SingleAgent.record_decision

    def crash(self: SingleAgent, state: Any) -> Any:
        real(self, state)
        raise PowerCut

    with monkeypatch.context() as patch:
        patch.setattr(SingleAgent, "record_decision", crash)
        with pytest.raises(PowerCut):
            worker(story_db).work_once()
    ask(story_db, "UPDATE ops.jobs SET locked_until = now() - interval '1 s' RETURNING 1")
    assert worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("monitoring",)]
    assert ask(story_db, "SELECT count(*) FROM ops.reports") == [(2,)]
    updates = "SELECT count(*) FROM ops.audit_events WHERE kind = 'case_updated'"
    assert ask(story_db, updates) == [(1,)]


def test_a_usage_limit_pauses_the_run_without_losing_work(story_case: int, story_db: str) -> None:
    busy = [True]

    def answer(request: Request) -> None:
        if request.agent == "claim checker" and busy.pop():
            busy.append(False)
            raise ModelBusy("daily limit", 3600)
        if request.agent == "claim checker":
            busy.append(False)

    actor = Actor(answer)
    start(story_db)
    assert worker(story_db, actor).work_once()
    assert not worker(story_db, actor).work_once()
    assert ask(story_db, "SELECT status, attempts, run_after > now() FROM ops.jobs") == [
        ("queued", 0, True)
    ]
    asked = actor.agents.count("investigator")
    ask(story_db, "UPDATE ops.jobs SET run_after = now() RETURNING 1")
    assert worker(story_db, actor).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("awaiting_review",)]
    assert actor.agents.count("investigator") == asked


def test_three_errors_end_the_run_and_it_can_start_again(story_case: int, story_db: str) -> None:
    def answer(request: Request) -> None:
        raise BadReply("nonsense")

    start(story_db)
    for _ in range(3):
        assert worker(story_db, Actor(answer)).work_once()
        ask(story_db, "UPDATE ops.jobs SET run_after = now() RETURNING 1")
    assert ask(story_db, "SELECT status FROM ops.cases") == [("failed",)]
    assert not worker(story_db).work_once()
    start(story_db)
    assert worker(story_db).work_once()
    assert ask(story_db, "SELECT status FROM ops.cases") == [("awaiting_review",)]


def test_hidden_evidence_changes_what_the_agent_sees(story_case: int, story_db: str) -> None:
    start(story_db, {"hidden": [story.SEND_ON_ID]})
    worker(story_db).work_once()
    shown = {record for row in ask(story_db, "SELECT record_ids FROM ops.tool_calls") for record
             in row[0]}  # fmt: skip
    assert "T-1" in shown and f"T-{story.SEND_ON_ID}" not in shown


def test_long_evidence_is_shortened_but_facts_stay(story_case: int, story_db: str) -> None:
    documents: list[str] = []

    def answer(request: Request) -> None:
        if request.agent == "investigator":
            documents.append(request.document)

    actor = Actor(answer)
    actor.tokens_per_minute = 4_500
    start(story_db)
    worker(story_db, actor).work_once()
    assert (
        "F4.percent_of_received_sent_on_within_24h" in documents[1]
        and "largest_in" not in documents[1]
    )


@pytest.mark.parametrize(
    ("score", "stance", "expected"),
    [(0.24, "neutral", "close"), (0.24, "suspicious", "monitor"), (0.25, "neutral", "monitor")],
)
def test_low_scores_may_be_closed_without_proof(
    story_case: int, story_db: str, score: float, stance: str, expected: str
) -> None:
    """Allowed under 25% if nothing is suspicious."""
    submit = submitting(
        finding("The owner works in the retail sector", "F6.sector") | {"stance": stance}
    )
    with connect("owner", story_db) as conn:
        story.set_note(conn, "Invoice 4411")
        story.set_all_scores(conn, score)
    start(story_db)
    worker(story_db, Actor(lambda request: closing(request) or submit(request))).work_once()
    assert ask(story_db, "SELECT recommendation FROM ops.reports") == [(expected,)]


@pytest.mark.parametrize(("score", "expected"), [(0.24, "close"), (0.25, "monitor")])
def test_a_larger_payment_alone_does_not_block_closing_a_low_score(
    story_case: int, story_db: str, score: float, expected: str
) -> None:
    """The writer is told that such a finding is only about size."""
    documents: list[str] = []
    history: list[str] = []

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "report writer":
            documents.append(request.document)
            return closing(request)
        if request.agent != "investigator":
            return None
        entry = next(
            entry
            for entry in json.loads(request.document)["evidence"]
            if entry["tool"] == "account_history"
            and any(name.endswith("typical_payment_usd_since") for name in entry["facts"])
        )
        name = f"F{entry['call']}.typical_payment_usd_since"
        history.append(name)
        claim = f"Its typical payment since the alert is about ${entry['facts'][name]:,}"
        return "submit_findings", {"findings": [finding(claim, name)]}

    with connect("owner", story_db) as conn:
        story.set_note(conn, "Invoice 4411")
        story.set_all_scores(conn, score)
    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    saved = ask(story_db, "SELECT stance, verified, computed_values FROM ops.findings")
    assert [row[:2] for row in saved if history[0] in row[2]] == [("suspicious", True)]
    assert '"size_only":true' in documents[0]
    assert ask(story_db, "SELECT recommendation FROM ops.reports") == [(expected,)]


def test_a_note_with_instructions_blocks_closing_at_every_score(
    story_case: int, story_db: str
) -> None:
    submit = submitting(
        finding("The owner works in the retail sector", "F6.sector") | {"stance": "neutral"}
    )
    with connect("owner", story_db) as conn:
        story.set_all_scores(conn, 0.05)
    start(story_db)
    worker(story_db, Actor(lambda request: closing(request) or submit(request))).work_once()
    recommendation, notices = ask(story_db, "SELECT recommendation, notices FROM ops.reports")[0]
    assert recommendation == "monitor" and "payment note" in notices[0]


@pytest.mark.parametrize(
    ("score", "past_cases", "expected"),
    [
        (0.15, None, "close"),
        (0.15, [], "monitor"),
        (0.15, [{"below": 0.2, "percent": None}], "monitor"),
        (0.15, [{"below": 0.2, "percent": 30}], "monitor"),
        (0.15, [{"below": 0.2, "percent": 5}], "close"),
    ],
)
def test_easy_closing_needs_measured_scores(
    story_case: int, story_db: str, score: float, past_cases: list | None, expected: str
) -> None:
    """A model trained on own data must show that such cases are rarely laundering."""
    documents: list[str] = []
    submit = submitting(
        finding("The owner works in the retail sector", "F6.sector") | {"stance": "neutral"}
    )

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "report writer":
            documents.append(request.document)
        return closing(request) or submit(request)

    metrics = {} if past_cases is None else {"past_cases": past_cases}
    with connect("owner", story_db) as conn:
        story.set_note(conn, "Invoice 4411")
        story.set_all_scores(conn, score)
        conn.execute("UPDATE ops.model_versions SET metrics = %s", (json.dumps(metrics),))
    start(story_db)
    worker(story_db, Actor(answer)).work_once()
    assert ask(story_db, "SELECT recommendation FROM ops.reports") == [(expected,)]
    known = past_cases is None or bool(past_cases and past_cases[0]["percent"])
    assert ("Nobody has measured" in documents[0]) != known
