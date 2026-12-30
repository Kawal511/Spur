import itertools
import json
from datetime import timedelta
from typing import Any

import pytest
from test_agent import Actor, PowerCut, ask, finding, start, worker

import story
from spur.agents.router import choose_system
from spur.agents.team import TeamAgent
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.fake import FakeModel
from spur.llm.types import BadReply, ModelBusy, Request
from spur.worker import Worker

FIRST_ROUND = {
    "planner", "money trail specialist", "behaviour specialist", "customer specialist", "defence",
    "claim checker", "judge",
}  # fmt: skip
STATUS = "SELECT status FROM ops.cases"


@pytest.mark.parametrize(
    ("risk", "alerts", "system"),
    [(0.1, 1, "single"), (0.2, 1, "team"), (0.79, 1, "team"), (0.8, 1, "single"), (0.1, 2, "team")],
)
def test_clear_single_alerts_go_to_one_agent(risk: float, alerts: int, system: str) -> None:
    assert choose_system(risk, alerts)[0] == system


def test_the_rules_choose_the_team_and_say_why(story_case: int, story_db: str) -> None:
    from spur.cases.workflow import start_investigation

    with connect("app", story_db) as conn:
        start_investigation(conn, story.CASE, None, {})
    assert ask(story_db, "SELECT system FROM ops.agent_runs") == [("team",)]
    assert "15 alerts" in ask(story_db, "SELECT message FROM ops.audit_events")[0][0]


def test_the_team_takes_a_case_to_the_analyst(story_case: int, story_db: str) -> None:
    actor = Actor()
    start(story_db, system="team")
    assert worker(story_db, actor).work_once()
    assert sorted(actor.agents) == sorted(FIRST_ROUND)
    assert ask(story_db, STATUS) == [("awaiting_review",)]
    agents = {row[0] for row in ask(story_db, "SELECT DISTINCT agent FROM ops.findings")}
    assert agents == {"money trail", "behaviour", "customer", "defence"}
    assert ask(story_db, "SELECT recommendation FROM ops.reports") == [("escalate",)]
    numbers = [row[0] for row in ask(story_db, "SELECT number FROM ops.findings ORDER BY 1")]
    assert numbers == list(range(1, len(numbers) + 1))


def test_specialists_read_only_their_part(story_case: int, story_db: str) -> None:
    seen: dict[str, set[str]] = {}

    def answer(request: Request) -> None:
        document = json.loads(request.document)
        seen[request.agent] = {call["tool"] for call in document.get("evidence", [])}

    start(story_db, system="team")
    worker(story_db, Actor(answer)).work_once()
    assert "money_trail" not in seen["customer specialist"]
    assert "customer_profile" not in seen["money trail specialist"]
    assert seen["judge"] == set()


def verdict(choice: str, **more: Any) -> tuple[str, dict[str, Any]]:
    summary = "The findings point in different directions."
    return "judge_case", {"recommendation": choice, "summary": summary, **more}


def test_an_open_question_gets_one_second_round(story_case: int, story_db: str) -> None:
    plans: list[dict[str, Any]] = []

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent == "planner":
            plans.append(json.loads(request.document))
        if request.agent == "judge":
            question = "Did the receiving account exist before?"
            return verdict("monitor", open_question=question, data_could_answer=True)
        return None

    actor = Actor(answer)
    start(story_db, system="team")
    worker(story_db, actor).work_once()
    assert [plan["open_question"] for plan in plans] == [
        "", "Did the receiving account exist before?",
    ]  # fmt: skip
    assert plans[1]["already_found"] and plans[1]["calls_left"] < plans[0]["calls_left"]
    assert actor.agents.count("judge") == 2 and actor.agents.count("customer specialist") == 1
    assert ask(story_db, "SELECT recommendation, open_question FROM ops.reports") == [
        ("monitor", "Did the receiving account exist before?")
    ]


def test_no_second_round_without_tokens(
    story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("spur.agents.team.MAX_TOKENS", 15_100)
    monitor = verdict("monitor", open_question="Is this account new?", data_could_answer=True)
    actor = Actor(lambda request: monitor if request.agent == "judge" else None)
    start(story_db, system="team")
    worker(story_db, actor).work_once()
    assert actor.agents.count("judge") == 1


def test_the_defence_is_asked_only_when_there_is_an_accusation(
    story_case: int, story_db: str
) -> None:
    calm = finding("The watchlist check found 1 possible match", "F12.possible_matches")

    def answer(request: Request) -> tuple[str, dict[str, Any]] | None:
        if request.agent.endswith("specialist"):
            return "submit_findings", {"findings": [calm | {"stance": "neutral"}]}
        return None

    actor = Actor(answer)
    start(story_db, system="team")
    worker(story_db, actor).work_once()
    assert "defence" not in actor.agents


def test_a_silent_specialist_does_not_stop_the_case(story_case: int, story_db: str) -> None:
    def answer(request: Request) -> None:
        if request.agent == "behaviour specialist":
            raise BadReply("nonsense")

    start(story_db, system="team")
    worker(story_db, Actor(answer)).work_once()
    assert ask(story_db, STATUS) == [("awaiting_review",)]
    notices = ask(story_db, "SELECT notices FROM ops.reports")[0][0]
    assert any("behaviour specialist" in notice for notice in notices)


@pytest.mark.parametrize("step", ["plan", "specialist", "defend", "verify", "judge", "report"])
def test_a_crashed_team_run_continues(
    story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    real = getattr(TeamAgent, step)

    def crash(self: TeamAgent, state: Any) -> Any:
        real(self, state)
        raise PowerCut

    start(story_db, system="team")
    with monkeypatch.context() as patch:
        patch.setattr(TeamAgent, step, crash)
        with pytest.raises(PowerCut):
            worker(story_db).work_once()
    ask(story_db, "UPDATE ops.jobs SET locked_until = now() - interval '1 s' RETURNING 1")
    assert worker(story_db).work_once()
    assert ask(story_db, STATUS) == [("awaiting_review",)]
    assert ask(story_db, "SELECT count(*) FROM ops.reports") == [(1,)]
    repeated = "SELECT count(*) - count(DISTINCT step) FROM ops.audit_events WHERE step <> ''"
    assert ask(story_db, repeated) == [(0,)]
    assert ask(story_db, "SELECT count(*) = max(number) FROM ops.findings") == [(True,)]


def test_a_busy_model_does_not_repeat_finished_specialists(story_case: int, story_db: str) -> None:
    busy = [True]

    def answer(request: Request) -> None:
        if request.agent == "customer specialist" and busy:
            busy.clear()
            raise ModelBusy("daily limit", 3600)

    actor = Actor(answer)
    start(story_db, system="team")
    worker(story_db, actor).work_once()
    ask(story_db, "UPDATE ops.jobs SET run_after = now() RETURNING 1")
    assert worker(story_db, actor).work_once()
    assert ask(story_db, STATUS) == [("awaiting_review",)]
    assert actor.agents.count("planner") == 1
    assert actor.agents.count("money trail specialist") == 1


def test_claims_are_checked_by_another_model_first() -> None:
    first, second = FakeModel(), FakeModel()
    first.name, second.name = "one", "two"
    client = ModelClient([first, second])
    assert client.order("judge")[0].name == "one"
    assert client.order("claim checker")[0].name == "two"


def test_code_states_the_clear_signs_itself(story_case: int, story_db: str) -> None:
    """A-300 paid A-1 $1,010 shortly before A-1 paid $1,000, so A-1 passed money on."""
    extra = story.payment(900, story.START - timedelta(hours=19), story.SHOP, 1, 1010)
    seen: list[list[str]] = []

    def answer(request: Request) -> None:
        if request.agent == "defence":
            seen.append(json.loads(request.document)["accusations"])

    with connect("owner", story_db) as conn:
        conn.execute(story.PAYMENT, extra)
    try:
        start(story_db, system="team")
        worker(story_db, Actor(answer)).work_once()
    finally:
        ask(story_db, "DELETE FROM core.transactions WHERE transaction_id = 900 RETURNING 1")
    found = ask(
        story_db, "SELECT claim, stance, verified FROM ops.findings WHERE agent = 'routine checks'"
    )
    claim = "A-1 received about $1,010 and sent on about $1,000 within 20.0 hours"
    assert found == [(claim, "suspicious", True)] and claim in seen[0]


def test_an_earlier_relation_is_innocent_evidence(story_case: int, story_db: str) -> None:
    earlier = story.payment(
        901, story.START - timedelta(days=3), story.RECEIVER, story.COLLECTOR, 5
    )
    with connect("owner", story_db) as conn:
        conn.execute(story.PAYMENT, earlier)
    try:
        start(story_db)
        worker(story_db).work_once()
    finally:
        ask(story_db, "DELETE FROM core.transactions WHERE transaction_id = 901 RETURNING 1")
    found = ask(
        story_db, "SELECT claim, stance, verified FROM ops.findings WHERE agent = 'routine checks'"
    )
    claim = "A-100 and A-200 had 1 payment between them before the strongest alert"
    assert found == [(claim, "innocent", True)]


@pytest.mark.parametrize("busy", [True, False])
def test_the_analyst_is_told_when_one_model_did_everything(
    story_case: int, story_db: str, busy: bool
) -> None:
    def answer(request: Request) -> None:
        if busy:
            raise ModelBusy("daily limit", 3600)

    first, second = Actor(answer), Actor()
    first.name = first.model = "one"
    second.name = second.model = "two"
    clock = itertools.count(0.0, 100.0).__next__
    start(story_db, system="team")
    client = ModelClient([first, second], story_db, use_cache=False, clock=clock)
    assert Worker(client, story_db).work_once()
    notices = ask(story_db, "SELECT notices FROM ops.reports")[0][0]
    assert any("same AI model" in notice for notice in notices) is busy
