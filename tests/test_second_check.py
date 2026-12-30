"""The second model answers in forms that do not always fit. No verdict may be lost for that."""

from itertools import count
from typing import Any

import pytest
from test_verification import ACCOUNT, checker  # noqa: F401

from spur.agents.checking import second_check
from spur.agents.prompts import JUDGE, LONGEST_REASON
from spur.llm.client import ModelClient
from spur.llm.types import Reply, Request, ToolRequest
from spur.verification.claims import Checked, ClaimChecker, Draft

NUMBERS = count(1)
LONG = "It is not clear what this number measures. " * 20


class Scripted:
    """A model that gives prepared forms. Its own name keeps its answers apart in the cache."""

    name = "scripted"
    requests_per_minute, tokens_per_minute = 1000, 100_000

    def __init__(self, *forms: list[dict[str, Any]]) -> None:
        self.model = f"scripted-{next(NUMBERS)}"
        self.forms = list(forms)
        self.asked: list[Request] = []

    def ask(self, request: Request) -> Reply:
        self.asked.append(request)
        call = ToolRequest(name="judge_claims", arguments={"verdicts": self.forms.pop(0)})
        return Reply(tool_calls=[call], input_tokens=10, output_tokens=5)


def verdict(number: int, supported: bool, why: str = "Matches the data") -> dict[str, Any]:
    return {"number": number, "supported": supported, "why": why}


def two_claims(checker: ClaimChecker) -> list[Checked]:  # noqa: F811
    drafts = [
        Draft(claim=text, stance="neutral", evidence=["F2.senders", ACCOUNT], confidence=0.9)
        for text in (f"{ACCOUNT} was paid by 14 senders", f"14 senders paid {ACCOUNT}")
    ]
    checked = [checker.check(draft) for draft in drafts]
    assert all(item.problem is None for item in checked)
    return checked


@pytest.fixture
def client_for(story_db: str) -> Any:
    return lambda model: ModelClient([model], db_name=story_db, fallback=False)


def test_a_long_reason_does_not_cancel_the_verdicts(
    checker: ClaimChecker,  # noqa: F811
    client_for: Any,
) -> None:
    model, checked = Scripted([verdict(1, True), verdict(2, False, LONG)]), two_claims(checker)
    notices, tokens = second_check(client_for(model), None, checker, checked)  # type: ignore[arg-type]
    assert (notices, tokens, len(model.asked)) == ([], 15, 1)
    assert checked[0].problem is None and not checked[0].by_code_only
    assert checked[1].problem is not None and checked[1].problem.endswith("...")
    assert len(checked[1].problem) < LONGEST_REASON + 50


def test_a_wrong_form_is_explained_once_and_not_repeated_from_the_cache(
    checker: ClaimChecker,  # noqa: F811
    client_for: Any,
) -> None:
    """The first form lacks a field. It is in the cache, and still must not block a later try."""
    broken = [{"number": 1, "why": "No verdict here"}]
    good = [verdict(1, True, "Second form"), verdict(2, True)]
    model, checked = Scripted(broken, good), two_claims(checker)
    assert second_check(client_for(model), None, checker, checked)[0] == []  # type: ignore[arg-type]
    assert "Your last answer was not accepted" in model.asked[1].instructions
    assert not any(item.problem or item.by_code_only for item in checked)


def test_two_wrong_forms_leave_a_notice(checker: ClaimChecker, client_for: Any) -> None:  # noqa: F811
    broken = [{"number": 1, "supported": "perhaps", "why": "Unclear"}]
    model, checked = Scripted(broken, broken), two_claims(checker)
    notices, tokens = second_check(client_for(model), None, checker, checked)  # type: ignore[arg-type]
    assert "checked by code only" in notices[0] and tokens == 30
    assert all(item.by_code_only and item.problem is None for item in checked)


def test_the_model_is_still_told_the_longest_reason() -> None:
    shape = JUDGE["function"]["parameters"]["properties"]["verdicts"]["items"]["properties"]["why"]
    assert shape["maxLength"] == LONGEST_REASON
