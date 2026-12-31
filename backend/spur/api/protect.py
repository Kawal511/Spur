"""Rules for every request, before any other code runs."""

from fastapi import status
from fastapi.exceptions import RequestValidationError
from fastapi.requests import Request
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MAX_BODY = 64 * 1024
HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=(), payment=()",
}


class TooLarge(Exception):
    """The request holds more than any form of the website can send."""


class Guard:
    """Refuse large requests while they arrive, and add protective headers to every answer."""

    def __init__(self, app: ASGIApp, private: bool = False) -> None:
        self.app = app
        self.headers = HEADERS | ({"Cache-Control": "no-store"} if private else {})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        size, started = 0, False

        async def counted() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY:
                raise TooLarge
            return message

        async def with_headers(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                MutableHeaders(scope=message).update(self.headers)
            await send(message)

        given = dict(scope["headers"]).get(b"content-length", b"0")
        try:
            if not given.isdigit() or int(given) > MAX_BODY:
                raise TooLarge
            await self.app(scope, counted, with_headers)
        except TooLarge:
            if not started:
                answer = JSONResponse(
                    {"detail": "This is too large to send."}, status.HTTP_413_CONTENT_TOO_LARGE
                )
                await answer(scope, receive, with_headers)


def invalid_input(_: Request, error: RequestValidationError) -> JSONResponse:
    """Name the fields that are wrong, without repeating what was typed: it can be a password."""
    problems = [
        {"loc": [str(part) for part in problem["loc"]], "type": problem["type"]}
        for problem in error.errors()
    ]
    return JSONResponse({"detail": problems}, status.HTTP_422_UNPROCESSABLE_CONTENT)
