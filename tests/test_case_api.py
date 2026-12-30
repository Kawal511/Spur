from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from psycopg import errors

import story
from spur.api import access, cases, passwords
from spur.api.main import app
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.fake import FakeModel
from spur.worker import Worker

PASSWORD = "correct horse battery"  # noqa: S105
CASE_URL = f"/cases/{story.CASE}"


@pytest.fixture
def db(story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("SPUR_DB_NAME", story_db)
    monkeypatch.setattr(cases, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(passwords, "COST", 2**4)
    with connect("app", story_db) as conn:
        for role in ("analyst", "manager", "admin"):
            user = access.NewUser(username=f"the-{role}", password=PASSWORD, role=role)
            assert access.create_user(conn, user)
    yield story_db


def browser() -> TestClient:
    return TestClient(app, base_url="https://testserver")


def signed_in(role: str) -> TestClient:
    client = browser()
    answer = client.post("/auth/login", json={"username": f"the-{role}", "password": PASSWORD})
    assert answer.status_code == 200
    client.headers["X-CSRF-Token"] = answer.json()["csrf_token"]
    return client


def work(db: str) -> None:
    assert Worker(ModelClient([FakeModel()], db), db).work_once()


def test_real_password_settings() -> None:
    """The other tests use a much faster setting."""
    saved = passwords.hash_password(PASSWORD)
    assert passwords.password_matches(PASSWORD, saved)
    assert not passwords.password_matches(PASSWORD + "x", saved)
    assert not passwords.password_matches(PASSWORD, None)
    assert passwords.COST * passwords.PARALLEL >= 2**14 * 5


def test_nothing_is_visible_without_signing_in(db: str) -> None:
    paths = [
        "",
        "/graph",
        "/transactions",
        "/findings",
        "/audit",
        "/events",
        "/guide",
        "/questions",
    ]
    for url in ["/cases", "/users", "/auth/me", *(CASE_URL + path for path in paths)]:
        assert browser().get(url).status_code == 401, url
    assert browser().post(f"{CASE_URL}/investigate").status_code == 401


def test_the_session_cookie_is_protected(db: str) -> None:
    answer = browser().post("/auth/login", json={"username": "THE-analyst ", "password": PASSWORD})
    cookie = answer.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "samesite=strict", "secure"))
    token = answer.cookies["spur_session"]
    with connect("app", db) as conn:
        saved = conn.execute("SELECT token_hash FROM ops.sessions").fetchone()[0]
        hashes = conn.execute("SELECT password_hash FROM ops.users").fetchall()
    assert token != saved and PASSWORD not in str(hashes)


def test_signing_out_ends_the_session(db: str) -> None:
    client = signed_in("analyst")
    token = client.cookies["spur_session"]
    assert client.post("/auth/logout").status_code == 204
    client.cookies.set("spur_session", token)
    assert client.get("/auth/me").status_code == 401


def test_changes_need_the_page_token(db: str) -> None:
    client = signed_in("analyst")
    client.headers["X-CSRF-Token"] = "wrong"
    assert client.post(f"{CASE_URL}/investigate").status_code == 403
    assert client.get(CASE_URL).status_code == 200


def test_wrong_passwords_pause_the_account(db: str) -> None:
    wrong = {"username": "the-analyst", "password": "wrong"}
    unknown = {"username": "nobody", "password": "wrong"}
    first = browser().post("/auth/login", json=wrong)
    assert first.status_code == 401
    assert first.json() == browser().post("/auth/login", json=unknown).json()
    for _ in range(4):
        browser().post("/auth/login", json=wrong)
    right = {"username": "the-analyst", "password": PASSWORD}
    assert browser().post("/auth/login", json=right).status_code == 429
    assert signed_in("manager")


def test_each_role_can_do_only_its_own_work(db: str) -> None:
    manager, admin, analyst = (signed_in(role) for role in ("manager", "admin", "analyst"))
    assert manager.get(CASE_URL).status_code == 200
    assert manager.post(f"{CASE_URL}/investigate").status_code == 403
    decision = {"action": "approve", "reason": "I am a manager"}
    assert manager.post(f"{CASE_URL}/decision", json=decision).status_code == 403
    assert admin.get(CASE_URL).status_code == 403
    assert analyst.get("/users").status_code == 403


def test_an_admin_manages_users(db: str) -> None:
    admin = signed_in("admin")
    new = {"username": "new.person", "password": PASSWORD, "role": "analyst"}
    made = admin.post("/users", json=new)
    assert made.status_code == 201 and "password" not in made.text
    assert admin.post("/users", json=new).status_code == 409
    assert admin.post("/users", json=new | {"password": "short"}).status_code == 422
    analyst = signed_in("analyst")
    ids = {user["username"]: user["user_id"] for user in admin.get("/users").json()}
    assert admin.post(f"/users/{ids['the-analyst']}/deactivate").status_code == 204
    assert analyst.get("/auth/me").status_code == 401
    assert admin.post(f"/users/{ids['the-admin']}/deactivate").status_code == 409


def test_the_queue_can_be_filtered(db: str) -> None:
    client = signed_in("analyst")
    page = client.get("/cases").json()
    assert page["total"] == 1
    case = page["cases"][0]
    assert (case["risk_percent"], case["risk_word"], case["alerts"]) == (70.0, "medium", 15)
    assert client.get("/cases", params={"risk": "high"}).json() == {"total": 0, "cases": []}
    assert client.get("/cases", params={"status": "new", "risk": "medium"}).json()["total"] == 1
    assert client.get("/cases", params={"order": "risk; DROP TABLE x"}).status_code == 422
    assert client.get("/cases/999").status_code == 404


def test_the_whole_flow_through_the_api(db: str) -> None:
    client = signed_in("analyst")
    assert client.get(CASE_URL).json()["report"] is None
    approve = {"action": "approve", "reason": "The evidence is clear"}
    assert client.post(f"{CASE_URL}/decision", json=approve).status_code == 409
    assert client.post(f"{CASE_URL}/investigate").status_code == 202
    assert client.post(f"{CASE_URL}/investigate").status_code == 409
    work(db)
    case = client.get(CASE_URL).json()
    assert case["status"] == "awaiting_review" and case["report"]["is_draft"]
    assert case["report"]["written_by"] == "AI agent"
    assert case["models"] == ["fake:fixed-rules-1"] and case["usage"]["model_calls"] == 7
    assert case["system"] == "team"
    findings = client.get(f"{CASE_URL}/findings").json()
    assert {item["agent"] for item in findings} >= {"money trail", "defence"}
    assert findings and all(item["evidence"] for item in findings)
    assert client.post(f"{CASE_URL}/decision", json={"action": "approve"}).status_code == 422
    assert client.post(f"{CASE_URL}/decision", json=approve).status_code == 202
    assert client.post(f"{CASE_URL}/decision", json=approve).status_code == 409
    work(db)
    case = client.get(CASE_URL).json()
    assert (case["status"], case["report"]["is_draft"]) == ("escalated", False)
    history = client.get(f"{CASE_URL}/audit").json()
    decision = next(event for event in history if event["kind"] == "decision")
    assert decision["username"] == "the-analyst"
    assert decision["detail"]["reason"] == "The evidence is clear"


def test_only_known_systems_can_be_chosen(db: str) -> None:
    client = signed_in("analyst")
    assert client.post(f"{CASE_URL}/investigate", json={"system": "robot"}).status_code == 422


def test_payments_stop_at_the_cut_off(db: str) -> None:
    client = signed_in("manager")
    page = client.get(f"{CASE_URL}/transactions", params={"limit": 200}).json()
    ids = {payment["transaction_id"] for payment in page["payments"]}
    assert page["total"] == len(ids) == 18
    assert not ids & {story.AFTER_CUTOFF_ID, story.TAIL_ID, story.STRANGER_ID}
    alerts = client.get(f"{CASE_URL}/transactions", params={"only_alerts": True}).json()
    assert alerts["total"] == 15
    graph = client.get(f"{CASE_URL}/graph").json()
    assert (len(graph["accounts"]), len(graph["payments"])) == (16, 15)


def test_live_progress_and_reconnecting(db: str) -> None:
    client = signed_in("analyst")
    client.post(f"{CASE_URL}/investigate", json={"system": "single"})
    work(db)
    assert client.get(CASE_URL).json()["system"] == "single"
    text = client.get(f"{CASE_URL}/events").text
    assert text.count("event: step") == 6 and text.count("event: finished") == 1
    ids = [int(line[4:]) for line in text.splitlines() if line.startswith("id: ")]
    again = client.get(f"{CASE_URL}/events", headers={"Last-Event-ID": str(ids[-2])}).text
    assert again.count("event: step") == 1


def test_labels_never_appear_in_any_answer(db: str) -> None:
    client = signed_in("analyst")
    client.post(f"{CASE_URL}/investigate")
    work(db)
    for path in [
        "",
        "/graph",
        "/transactions",
        "/findings",
        "/audit",
        "/events",
        "/guide",
        "/questions",
    ]:
        text = client.get(CASE_URL + path).text.lower()
        assert not any(word in text for word in ("is_laundering", "ground_truth", "scheme"))


@pytest.mark.parametrize("table", ["audit_events", "decisions", "findings", "tool_calls"])
@pytest.mark.parametrize("change", ["DELETE FROM", "TRUNCATE"])
def test_history_cannot_be_removed(story_db: str, table: str, change: str) -> None:
    for role in ("app", "agent", "pipeline"):
        with connect(role, story_db) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(f"{change} ops.{table}")


def test_history_cannot_be_rewritten_and_agents_cannot_write(story_db: str) -> None:
    for statement in (
        "UPDATE ops.audit_events SET message = 'x'",
        "UPDATE ops.decisions SET reason = 'x'",
        "UPDATE ops.findings SET verified = true",
        "UPDATE ops.cases SET risk = 0",
    ):
        with connect("app", story_db) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(statement)
    for statement in (
        "UPDATE ops.cases SET status = 'closed'",
        "INSERT INTO ops.audit_events (kind, message) VALUES ('x', 'x')",
        "SELECT * FROM ops.users",
        "SELECT * FROM checkpoints.checkpoints",
    ):
        with connect("agent", story_db) as conn, pytest.raises(errors.InsufficientPrivilege):
            conn.execute(statement)
