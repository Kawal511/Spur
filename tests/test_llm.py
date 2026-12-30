import json

import httpx
import pytest
from pydantic import SecretStr

from spur.agents import prompts
from spur.db.connection import connect
from spur.llm.client import Budget, Limiter, ModelClient
from spur.llm.http import HttpProvider
from spur.llm.setup import make_client
from spur.llm.types import (
    BadReply,
    ModelBusy,
    ModelRefused,
    NoAccess,
    Reply,
    Request,
    ToolRequest,
)
from spur.settings import Settings

REQUEST = Request(agent="tester", instructions="Be brief", document="{}", tools=[])
GOOD = Reply(tool_calls=[ToolRequest(name="go", arguments={})], input_tokens=10, output_tokens=5)


class Scripted:
    """A provider that gives prepared answers in order."""

    model = "script"
    requests_per_minute = 1000
    tokens_per_minute = 100_000

    def __init__(self, *answers: Reply | Exception, name: str = "scripted") -> None:
        self.name = name
        self.answers = list(answers)
        self.asked = 0

    def ask(self, request: Request) -> Reply:
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def pauses() -> list[float]:
    return []


def client(db: str, pauses: list[float], *providers: Scripted, cache: bool = False) -> ModelClient:
    return ModelClient(list(providers), db, use_cache=cache, sleep=pauses.append)


def test_short_waits_are_retried(story_case: int, story_db: str, pauses: list[float]) -> None:
    provider = Scripted(ModelBusy("busy", 4), BadReply("odd"), GOOD)
    assert client(story_db, pauses, provider).ask(REQUEST) == GOOD
    assert (provider.asked, pauses) == (3, [4])


def test_a_long_wait_moves_on_to_the_next_provider(
    story_case: int, story_db: str, pauses: list[float]
) -> None:
    first, second = Scripted(ModelBusy("daily limit", 9000)), Scripted(GOOD, name="backup")
    assert client(story_db, pauses, first, second).ask(REQUEST) == GOOD
    assert (first.asked, second.asked, pauses) == (1, 1, [])


def test_when_every_provider_is_busy_the_shortest_wait_is_reported(
    story_db: str, pauses: list[float]
) -> None:
    providers = Scripted(ModelBusy("a", 9000)), Scripted(ModelBusy("b", 700), name="backup")
    with pytest.raises(ModelBusy) as caught:
        client(story_db, pauses, *providers).ask(REQUEST)
    assert caught.value.wait_seconds == 700


def test_refusals_are_not_retried(story_db: str, pauses: list[float]) -> None:
    provider = Scripted(ModelRefused("wrong key"))
    with pytest.raises(ModelRefused, match="wrong key"):
        client(story_db, pauses, provider).ask(REQUEST)
    assert provider.asked == 1


def test_saved_answers_are_reused_and_logged(
    story_case: int, story_db: str, pauses: list[float]
) -> None:
    provider = Scripted(GOOD, GOOD)
    cached = client(story_db, pauses, provider, cache=True)
    assert cached.ask(REQUEST) == cached.ask(REQUEST)
    assert provider.asked == 1
    client(story_db, pauses, provider, cache=False).ask(REQUEST)
    assert provider.asked == 2
    with connect("app", story_db) as conn:
        calls = conn.execute("SELECT cached FROM ops.llm_calls ORDER BY llm_call_id").fetchall()
    assert calls == [(False,), (True,), (False,)]


def test_the_limiter_keeps_both_limits() -> None:
    now = [100.0]
    limiter = Limiter(requests=2, tokens=1000, clock=lambda: now[0])
    assert limiter.wait(900) == 0
    limiter.record(900)
    assert limiter.wait(100) == 0
    assert limiter.wait(200) == 60
    now[0] = 130
    limiter.record(50)
    assert limiter.wait(10) == 30
    now[0] = 161
    assert limiter.wait(900) == 0


def test_a_request_that_can_never_fit_is_refused(story_db: str, pauses: list[float]) -> None:
    provider = Scripted(GOOD)
    huge = REQUEST.model_copy(update={"document": "x" * 400_000})
    with pytest.raises(ModelRefused, match="too large"):
        client(story_db, pauses, provider).ask(huge)
    assert (provider.asked, pauses) == (0, [])


def over_http(status: int, body: object, headers: dict[str, str] | None = None) -> HttpProvider:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer secret-key"
        assert str(request.url) == "https://model.test/v1/chat/completions"
        return httpx.Response(status, json=body, headers=headers)

    return HttpProvider(
        "web", "https://model.test/v1/", "m", SecretStr("secret-key"), 10, 8000,
        httpx.MockTransport(answer),
    )  # fmt: skip


def chat(calls: list[dict] | None) -> dict:
    return {
        "choices": [{"message": {"content": "hello", "tool_calls": calls}}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
    }


def test_a_normal_web_reply() -> None:
    call = {"function": {"name": "go", "arguments": json.dumps({"a": 1})}}
    reply = over_http(200, chat([call])).ask(REQUEST)
    assert reply.tool_calls == [ToolRequest(name="go", arguments={"a": 1})]
    assert (reply.input_tokens, reply.output_tokens) == (7, 3)


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (429, {}, ModelBusy),
        (503, {}, ModelBusy),
        (400, {"error": {"code": "tool_use_failed"}}, BadReply),
        (401, {"error": "bad key secret-key"}, NoAccess),
        (402, {"error": "no credit"}, NoAccess),
        (404, {}, ModelRefused),
        (200, chat(None), BadReply),
        (200, chat([{"function": {"name": "go", "arguments": "{broken"}}]), BadReply),
        (200, chat([{"function": {"name": "go", "arguments": "[1]"}}]), BadReply),
        (200, {"unexpected": True}, BadReply),
    ],
)
def test_web_problems_are_sorted_and_never_show_the_key(
    status: int, body: object, expected: type[Exception]
) -> None:
    with pytest.raises(expected) as caught:
        over_http(status, body).ask(REQUEST)
    assert "secret-key" not in str(caught.value)


def test_the_provider_says_how_long_to_wait() -> None:
    with pytest.raises(ModelBusy) as caught:
        over_http(429, {}, {"retry-after": "120"}).ask(REQUEST)
    assert caught.value.wait_seconds == 120


def test_provider_settings() -> None:
    fake = make_client(Settings(llm_providers="fake"))
    assert fake.describe() == ["fake:fixed-rules-1"]
    real = Settings(llm_providers="groq,gemini", groq_api_key="a", gemini_api_key="b")
    assert [name.split(":")[0] for name in make_client(real).describe()] == ["groq", "gemini"]
    for wrong in ("groq,fake", "unknown", ""):
        with pytest.raises((RuntimeError, ValueError)):
            make_client(Settings(llm_providers=wrong, groq_api_key="a"))
    with pytest.raises(RuntimeError, match="SPUR_GROQ_API_KEY"):
        make_client(Settings(llm_providers="groq", groq_api_key=""))


def test_forms_are_written_out_in_full() -> None:
    """A model that ignores references would not see which fields a finding needs."""
    for form in (prompts.SUBMIT, prompts.JUDGE, prompts.WRITE):
        assert "$ref" not in str(form) and "$defs" not in str(form)
    finding = prompts.SUBMIT["function"]["parameters"]["properties"]["findings"]["items"]
    assert set(finding["required"]) == {"claim", "stance", "evidence", "confidence"}


def test_the_same_bad_answer_is_not_requested_three_times(
    story_case: int, story_db: str, pauses: list[float]
) -> None:
    first = Scripted(BadReply("odd"), BadReply("odd"))
    assert client(story_db, pauses, first, Scripted(GOOD, name="backup")).ask(REQUEST) == GOOD
    assert first.asked == 2


def test_a_provider_without_access_is_replaced_only_when_that_is_allowed(
    story_case: int, story_db: str, pauses: list[float]
) -> None:
    broke, backup = Scripted(NoAccess("no credit"), NoAccess("no credit")), Scripted(GOOD, name="b")
    assert client(story_db, pauses, broke, backup).ask(REQUEST) == GOOD
    strict = ModelClient([broke, backup], story_db, use_cache=False, fallback=False)
    with pytest.raises(NoAccess, match="no credit"):
        strict.ask(REQUEST)


def test_without_fallback_each_agent_keeps_its_own_model(story_db: str) -> None:
    writer, checker = Scripted(name="writer"), Scripted(name="checker")
    strict = ModelClient([writer, checker], story_db, fallback=False)
    assert strict.order("judge") == [writer] and strict.order("claim checker") == [checker]


def test_spending_stops_at_the_limit(story_case: int, story_db: str) -> None:
    """GOOD costs 10 x $1 + 5 x $2 per million, so two answers cost $0.00004."""
    provider = Scripted(GOOD, GOOD, GOOD)
    budgets = {"scripted": Budget(1, 2, 0.00004)}
    strict = ModelClient([provider], story_db, use_cache=False, fallback=False, budgets=budgets)
    strict.ask(REQUEST)
    strict.ask(REQUEST)
    assert strict.spent("scripted") == pytest.approx(0.00004)
    with pytest.raises(NoAccess, match="spending limit"):
        strict.ask(REQUEST)
    assert provider.asked == 2


def test_cerebras_has_a_budget() -> None:
    settings = Settings(cerebras_api_key="a", gemini_api_key="b", cerebras_budget_usd=2)
    made = make_client(settings, order="cerebras,gemini", fallback=False)
    assert made.describe()[0] == "cerebras:gpt-oss-120b" and made.budgets["cerebras"].limit == 2
