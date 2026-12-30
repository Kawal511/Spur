"""Talk to any service that follows the OpenAI chat format, such as Groq and Gemini."""

import json
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from spur.llm.types import (
    BadReply,
    ModelBusy,
    ModelRefused,
    NoAccess,
    Reply,
    Request,
    ToolRequest,
)

MAX_ANSWER_TOKENS = 2000
DEFAULT_WAIT = 30.0


class HttpProvider:
    def __init__(
        self,
        name: str,
        url: str,
        model: str,
        key: SecretStr,
        requests_per_minute: int,
        tokens_per_minute: int,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.requests_per_minute = requests_per_minute
        self.tokens_per_minute = tokens_per_minute
        self._http = httpx.Client(
            base_url=url,
            headers={"Authorization": f"Bearer {key.get_secret_value()}"},
            timeout=90,
            transport=transport,
        )

    def ask(self, request: Request) -> Reply:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": request.instructions},
                {"role": "user", "content": request.document},
            ],
            "tools": request.tools,
            "tool_choice": "required",
            "temperature": 0,
            "reasoning_effort": "low",
            "max_completion_tokens": MAX_ANSWER_TOKENS,
        }
        try:
            response = self._http.post("chat/completions", json=body)
        except httpx.TransportError as error:
            raise ModelBusy(f"{self.name} could not be reached", 5) from error
        if response.status_code == 429:
            raise ModelBusy(f"{self.name} has reached a usage limit", wait_time(response))
        if response.status_code >= 500:
            raise ModelBusy(f"{self.name} returned error {response.status_code}", 5)
        if response.status_code == 400 and "tool_use_failed" in response.text:
            raise BadReply(
                f"{self.name} wrote a tool call that does not fit: {response.text[:300]}"
            )
        if response.status_code in (401, 402, 403):
            raise NoAccess(f"{self.name} gives no access ({response.status_code})")
        if response.status_code >= 400:
            raise ModelRefused(f"{self.name} refused the request ({response.status_code})")
        return read_reply(response)


def wait_time(response: httpx.Response) -> float:
    try:
        return max(1.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return DEFAULT_WAIT


def read_reply(response: httpx.Response) -> Reply:
    """Accept only a reply with at least one well-formed tool call."""
    try:
        body: dict[str, Any] = response.json()
        calls = [
            ToolRequest(
                name=call["function"]["name"],
                arguments=json.loads(call["function"]["arguments"] or "{}"),
            )
            for call in body["choices"][0]["message"].get("tool_calls") or []
        ]
        usage = body.get("usage") or {}
        reply = Reply(
            tool_calls=calls,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )
    except (ValueError, KeyError, IndexError, TypeError, ValidationError) as error:
        raise BadReply("The model's reply could not be read") from error
    if not reply.tool_calls:
        raise BadReply("The model answered with text instead of a tool call")
    return reply
