"""The shapes shared by the model client and its providers."""

from typing import Any, Protocol

from pydantic import BaseModel


class ToolRequest(BaseModel):
    name: str
    arguments: dict[str, Any]


class Reply(BaseModel):
    tool_calls: list[ToolRequest]
    input_tokens: int
    output_tokens: int


class Request(BaseModel):
    """One question: fixed instructions, a JSON document with the evidence, and allowed answers.

    The model must always answer by calling a tool, so every answer has a schema.
    """

    agent: str
    instructions: str
    document: str
    tools: list[dict[str, Any]]

    def estimated_tokens(self) -> int:
        """A cautious guess: numbers and IDs use more tokens than normal text."""
        text = len(self.instructions) + len(self.document) + len(str(self.tools))
        return text // 3


class ModelBusy(Exception):
    """A temporary problem, such as a rate limit. Worth trying again after the wait."""

    def __init__(self, message: str, wait_seconds: float) -> None:
        super().__init__(message)
        self.wait_seconds = wait_seconds


class BadReply(Exception):
    """The model answered, but not in a usable form."""


class ModelRefused(Exception):
    """A problem that trying again will not solve, such as a wrong key."""


class NoAccess(Exception):
    """The provider wants money or a valid key, or our own spending limit is reached.

    It is not a kind of ModelRefused, because agents carry on after a refusal. An evaluation must
    stop here instead, or it would grade answers that were never written.
    """


class Provider(Protocol):
    name: str
    model: str
    requests_per_minute: int
    tokens_per_minute: int

    def ask(self, request: Request) -> Reply: ...
