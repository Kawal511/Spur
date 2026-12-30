"""The second check: a model reads each claim that code has already accepted."""

import json
import logging
from typing import Any

from pydantic import ValidationError

from spur.agents import prompts
from spur.llm.client import ModelClient
from spur.llm.types import BadReply, ModelRefused, Request
from spur.tools.toolbox import ToolResult
from spur.verification.claims import Checked, ClaimChecker, LedgerEntry

logger = logging.getLogger("spur.checking")


def evidence_view(entry: LedgerEntry, with_rows: bool = True) -> dict[str, Any]:
    """Show a tool result with fact names the agent can copy, such as F2.senders."""
    facts = {f"F{entry.number}.{name}": value for name, value in entry.facts.items()}
    view = {"call": entry.number, "tool": entry.tool, "inputs": entry.inputs, "facts": facts}
    return view | entry.rows if with_rows else view


def compact(document: dict[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, separators=(",", ":"))


def claim_view(number: int, item: Checked, checker: ClaimChecker) -> dict[str, Any]:
    """Name the tool results the claim cites, and show its payments."""
    payments = [name for name in item.draft.evidence if name.startswith("T-")]
    return {
        "number": number,
        "claim": item.draft.claim,
        "stance": item.draft.stance,
        "cites": list(item.draft.evidence),
        "payments": [
            checker.toolbox.row(checker.payments[int(name[2:])], ToolResult()) for name in payments
        ],
    }


def request_for(claims: list[dict[str, Any]], checker: ClaimChecker) -> Request:
    """Show each cited tool result in full, because a single number is easy to misread."""
    calls = sorted(
        {int(name[1:].split(".")[0]) for c in claims for name in c["cites"] if name[0] == "F"}
    )
    results = []
    for call in calls:
        entry = checker.ledger[call]
        results.append(evidence_view(entry, with_rows=False) | {"note": entry.rows.get("note", "")})
    return Request(
        agent="claim checker",
        instructions=prompts.CHECK,
        document=compact({"claims": claims, "results": results}),
        tools=[prompts.JUDGE],
    )


def ask_for_verdicts(
    client: ModelClient, run_id: str, request: Request
) -> tuple[prompts.JudgeClaims | None, int]:
    """A form that does not fit is explained to the model once. Returns the tokens used as well.

    The second request differs from the first, so the cache cannot give the same bad form again.
    """
    tokens = 0
    for _ in range(2):
        try:
            reply = client.ask(request, run_id)  # type: ignore[arg-type]
        except (BadReply, ModelRefused) as error:
            logger.warning("Run %s, claim checker: %s", run_id, error)
            return None, tokens
        tokens += reply.input_tokens + reply.output_tokens
        try:
            return prompts.JudgeClaims.model_validate(reply.tool_calls[0].arguments), tokens
        except ValidationError as error:
            first = error.errors()[0]
            problem = f"{first['loc']}: {first['msg']}"
            logger.warning("Run %s, claim checker: %s", run_id, problem)
        note = f"\n\nYour last answer was not accepted. {problem}. Answer again."
        request = request.model_copy(update={"instructions": request.instructions + note})
    return None, tokens


def second_check(
    client: ModelClient, run_id: str, checker: ClaimChecker, checked: list[Checked]
) -> tuple[list[str], int]:
    """Mark claims that do not follow from their evidence. No verdict means the claim fails.

    Long lists are checked in parts that fit the model's limit. Returns notices for the analyst
    and the tokens used.
    """
    open_claims = {n: c for n, c in enumerate(checked, start=1) if c.problem is None}
    waiting = [claim_view(number, item, checker) for number, item in open_claims.items()]
    notices: list[str] = []
    tokens, limit = 0, client.largest_request("claim checker")
    while waiting:
        size = len(waiting)
        while size > 1 and request_for(waiting[:size], checker).estimated_tokens() > limit:
            size -= 1
        part, waiting = waiting[:size], waiting[size:]
        answer, used = ask_for_verdicts(client, run_id, request_for(part, checker))
        tokens += used
        if answer is None:
            notices = ["Some claims were checked by code only: the second check did not work."]
            for claim in part:
                open_claims[claim["number"]].by_code_only = True
            continue
        verdicts = {verdict.number: verdict for verdict in answer.verdicts}
        for claim in part:
            item, verdict = open_claims[claim["number"]], verdicts.get(claim["number"])
            if verdict is None:
                item.problem = "The second check gave no answer for this claim"
            elif not verdict.supported:
                item.problem = f"Does not follow from the evidence: {verdict.why}"
    return notices, tokens
