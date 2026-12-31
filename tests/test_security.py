"""Attacks on the website: without a login, with odd input, with large input, and with guessing."""

import threading

import pytest
from fastapi.routing import APIRoute
from test_case_api import CASE_URL, PASSWORD, browser, db, signed_in, work  # noqa: F401

from spur.api import access, passwords, protect
from spur.api.main import app
from spur.db.connection import connect

OPEN_TO_ALL = {"/health", "/auth/login"}
VALUES = {"case_id": "1", "user_id": "1", "kind": "held"}
ODD = ["\x00", "a\x00b", "\ud800", "\u202e", "'; DROP TABLE ops.users; --", "{{7*7}}", "%s%s%n"]
NEW = "a much better sentence"


def every_route() -> list[tuple[str, str]]:
    found = []
    todo = list(app.routes)
    while todo:
        route = todo.pop()
        if isinstance(route, APIRoute):
            path = route.path
            for name, value in VALUES.items():
                path = path.replace(f"{{{name}}}", value)
            found += [(method, path) for method in route.methods]
        else:
            inner = getattr(route, "original_router", None)
            todo += getattr(inner or route, "routes", [])
    return found


def test_every_address_needs_a_login(db: str) -> None:  # noqa: F811
    routes = [(m, p) for m, p in every_route() if p not in OPEN_TO_ALL]
    assert len(routes) >= 20 and not any("{" in path for _, path in routes)
    for method, path in routes:
        assert browser().request(method, path).status_code == 401, (method, path)


def test_every_change_needs_the_page_token(db: str) -> None:  # noqa: F811
    client = signed_in("analyst")
    del client.headers["X-CSRF-Token"]
    for token in (b"", b"wrong", b"\xe9\xff"):
        for method, path in every_route():
            if method != "GET" and path not in OPEN_TO_ALL:
                answer = client.request(method, path, headers=[(b"x-csrf-token", token)])
                assert answer.status_code == 403, (method, path)


@pytest.mark.parametrize("text", ODD)
def test_odd_text_never_breaks_the_server(db: str, text: str) -> None:  # noqa: F811
    import json

    def send(client, path: str, body: dict) -> int:  # noqa: ANN001
        answer = client.post(
            path, content=json.dumps(body), headers={"Content-Type": "application/json"}
        )
        assert "Traceback" not in answer.text
        return answer.status_code

    assert send(browser(), "/auth/login", {"username": text, "password": PASSWORD}) in (401, 422)
    assert send(browser(), "/auth/login", {"username": "the-admin", "password": text}) in (401, 422)
    client = signed_in("analyst")
    long = f"because {text}"
    decision = {"action": "reject", "outcome": "close", "reason": long, "summary": long}
    assert send(client, f"{CASE_URL}/decision", decision) in (409, 422)
    assert send(client, f"{CASE_URL}/questions", {"question": f"Who is {text}?"}) in (409, 422)
    if text != "\ud800":
        assert client.get("/cases", params={"q": text}).status_code == 200


def test_saved_text_has_no_hidden_characters(db: str) -> None:  # noqa: F811
    client = signed_in("analyst")
    client.post(f"{CASE_URL}/investigate")
    work(db)
    reason = "Checked\u202e with\x00 the bank\nSecond line"
    answer = client.post(
        f"{CASE_URL}/decision", json={"action": "reject", "outcome": "close", "reason": reason}
    )
    assert answer.status_code == 202
    saved = client.get(CASE_URL).json()["decision"]["reason"]
    assert saved == "Checked with the bank\nSecond line"


def test_large_requests_are_refused(db: str) -> None:  # noqa: F811
    big = b'{"username": "' + b"a" * protect.MAX_BODY + b'"}'
    assert browser().post("/auth/login", content=big).status_code == 413

    def pieces():  # noqa: ANN202
        yield from (b"a" * 10_000 for _ in range(20))

    assert browser().post("/auth/login", content=pieces()).status_code in (400, 413)


def test_a_wrong_form_does_not_repeat_the_password(db: str) -> None:  # noqa: F811
    secret = "x" * 300
    answer = browser().post("/auth/login", json={"username": "a", "password": secret})
    assert answer.status_code == 422 and secret not in answer.text


def test_answers_are_private_and_the_help_page_is_closed(db: str) -> None:  # noqa: F811
    client = signed_in("analyst")
    for path in ("/cases", "/auth/me", "/nothing"):
        headers = client.get(path).headers
        assert headers["cache-control"] == "no-store"
        assert headers["x-content-type-options"] == "nosniff"
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_a_password_typed_as_a_username_is_not_stored(db: str) -> None:  # noqa: F811
    typed = "My secret Passw0rd!"
    assert (
        browser().post("/auth/login", json={"username": typed, "password": "x"}).status_code == 401
    )
    with connect("owner", db) as conn:
        stored = conn.execute("SELECT string_agg(detail::text, '') FROM ops.audit_events")
        assert "secret" not in (stored.fetchone()[0] or "").lower()


@pytest.mark.parametrize(
    ("password", "allowed"),
    [
        ("short", False), ("aaaaaaaaaaaaaaaa", False), ("the-analyst-2026", False),
        ("password123456", False), ("Welcome2026!!", False), (NEW, True),
    ],
)  # fmt: skip
def test_easy_passwords_are_refused(db: str, password: str, allowed: bool) -> None:  # noqa: F811
    assert (passwords.weakness(password, "the-analyst") is None) == allowed
    answer = signed_in("analyst").post(
        "/auth/password", json={"current": PASSWORD, "new": password}
    )
    assert answer.status_code == (204 if allowed else 409)


def test_a_new_password_ends_every_session(db: str) -> None:  # noqa: F811
    here, elsewhere = signed_in("analyst"), signed_in("analyst")
    other_person = signed_in("manager")
    assert here.post("/auth/password", json={"current": PASSWORD, "new": NEW}).status_code == 204
    assert here.get("/auth/me").status_code == elsewhere.get("/auth/me").status_code == 401
    assert other_person.get("/auth/me").status_code == 200

    def sign_in(password: str) -> int:
        body = {"username": "the-analyst", "password": password}
        return browser().post("/auth/login", json=body).status_code

    assert (sign_in(PASSWORD), sign_in(NEW)) == (401, 200)


def test_a_stolen_session_cannot_guess_the_password(db: str) -> None:  # noqa: F811
    client = signed_in("analyst")
    body = {"current": "wrong wrong wrong", "new": NEW}
    codes = [client.post("/auth/password", json=body).status_code for _ in range(6)]
    assert codes == [409] * access.MAX_FAILURES + [429]


def test_many_sign_ins_at_once_cannot_use_up_the_memory(
    db: str,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(passwords, "LONGEST_WAIT", 0.01)
    monkeypatch.setattr(passwords, "AT_ONCE", threading.BoundedSemaphore(1))
    with passwords.AT_ONCE:
        answer = browser().post("/auth/login", json={"username": "the-admin", "password": "x"})
    assert answer.status_code == 503 and "Try again" in answer.json()["detail"]
