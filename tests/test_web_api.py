"""The parts of the API that the website needs: lists, evidence views, runs and results."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_case_api import CASE_URL, db, signed_in, work  # noqa: F401

import story
from spur.api import schema, site, views
from spur.cases.describe import describe_all
from spur.db.connection import connect

CALLS = {
    1: {"tool": "case_overview", "inputs": {}, "facts": {}, "result": {}},
    2: {"tool": "customer_profile", "inputs": {"account": "A-7"}, "facts": {}, "result": {}},
    3: {
        "tool": "find_relays",
        "inputs": {},
        "facts": {},
        "result": {"relays": [{"in": {"id": "T-1"}, "out": {"id": "T-2"}}]},
    },
    4: {
        "tool": "find_patterns",
        "inputs": {},
        "facts": {},
        "result": {
            "shapes": [
                {"shape": "chain", "centre": "A-1", "payments": ["T-9"]},
                {"shape": "fan-in", "centre": "A-5", "payments": ["T-3", "T-4"]},
                {"shape": "scatter-gather", "centre": "A-6", "payments": ["T-5"]},
            ]
        },
    },
    5: {"tool": "account_history", "inputs": {"account": "A-8"}, "facts": {}, "result": {}},
}


@pytest.fixture
def described(db: str) -> str:  # noqa: F811
    describe_all(db)
    return db


@pytest.mark.parametrize(
    ("ids", "kind", "payments"),
    [
        (["T-1", "T-2"], "amounts", {1, 2}),
        (["A-7"], "customers", set()),
        (["F2.owner", "F2.sector", "F1.alerts"], "customers", set()),
        (["F3.best_hours_between", "A-9"], "held", {1, 2}),
        (["F4.fan_in_size"], "collected", {3, 4}),
        (["F4.shapes_found"], "split", {5}),
        (["F5.payments_in_since"], "before_after", set()),
        (["F99.unknown"], "flagged", set()),
        ([], "flagged", set()),
    ],
)
def test_the_evidence_decides_the_view(ids: list[str], kind: str, payments: set[int]) -> None:
    choice = views.choose(ids, CALLS)
    assert (choice.kind, choice.payments) == (kind, payments)


def test_every_view_has_a_place() -> None:
    assert set(views.SHAPES.values()) | set(views.TOOLS.values()) == set(views.ORDER)


def test_cases_are_described_once_and_can_be_filtered(described: str) -> None:
    assert describe_all(described) == 0
    reader = signed_in("manager")
    case = reader.get("/cases").json()["cases"][0]
    assert case["pattern"] == "collected" and case["name"] == f"Shop {story.COLLECTOR}"
    assert case["key_fact"] == "14 senders, 1 receiver"
    for chosen, total in [
        ({"q": "shop 100"}, 1), ({"q": "Case 1"}, 1), ({"q": "nobody"}, 0),
        ({"q": "%"}, 0), ({"pattern": "collected"}, 1), ({"pattern": "back"}, 0),
        ({"risk": "medium"}, 1), ({"day": "2022-09-06"}, 1), ({"day": "2022-09-07"}, 0),
    ]:  # fmt: skip
        assert reader.get("/cases", params=chosen).json()["total"] == total, chosen
        counted = reader.get("/counts", params=chosen).json()["groups"]
        assert sum(group["cases"] for group in counted) == total, chosen


def test_a_run_shows_its_steps_and_a_view_for_each_claim(described: str) -> None:
    analyst = signed_in("analyst")
    assert analyst.get(f"{CASE_URL}/run").json() is None
    assert analyst.get(f"{CASE_URL}/evidence").json() == []
    analyst.post(f"{CASE_URL}/investigate", json={"system": "team"})
    work(described)
    run = analyst.get(f"{CASE_URL}/run").json()
    assert run["status"] == "awaiting_review" and run["seconds"] >= 0
    assert run["steps"][0]["step"] == "prepare"
    assert any(step["questions"] for step in run["steps"])
    assert run["tools"][0]["text"] == "Reading the flagged payments of the case"
    assert run["passed"] == sum(claim["verified"] for claim in run["findings"])
    evidence = analyst.get(f"{CASE_URL}/evidence").json()
    assert evidence[0]["view"]["kind"] == "collected" and evidence[0]["view"]["payments"]
    shown = [claim["number"] for group in evidence for claim in group["claims"]]
    assert sorted(shown) == [c["number"] for c in run["findings"] if c["verified"]]
    late = {story.AFTER_CUTOFF_ID, story.TAIL_ID, story.STRANGER_ID}
    drawn = {p["transaction_id"] for group in evidence for p in group["view"]["payments"]}
    assert not drawn & late
    home = analyst.get("/overview").json()
    assert home["ready_total"] == 1 and home["last_run"]["case_id"] == story.CASE
    assert analyst.get("/runs").json()[0]["run_id"] == run["run_id"]


def test_a_view_never_shows_a_payment_after_the_cut_off(described: str) -> None:
    choice = views.Choice("amounts", {story.SEND_ON_ID, story.AFTER_CUTOFF_ID, story.TAIL_ID})
    with connect("app", described) as conn:
        view = views.draw(conn, story.CASE, choice, {})
    assert [p.transaction_id for p in view.payments] == [story.SEND_ON_ID]


def test_a_shape_is_drawn_with_all_of_its_payments(described: str) -> None:
    """The pattern tool names one payment for each pair. Account 4 got nothing from the shop."""
    begin = story.START
    extra = [story.payment(80, begin, 1, story.COLLECTOR, 5)]
    extra += [story.payment(80 + n, begin, story.SHOP, n, 5) for n in (1, 2, 3)]
    with connect("owner", described) as conn:
        conn.cursor().executemany(story.PAYMENT, extra)
        collected = views.whole_shape(conn, story.CASE, views.Choice("collected", {1, 2}))
        split = views.whole_shape(conn, story.CASE, views.Choice("split", {81, 1}))
        conn.rollback()
    assert collected == {1, 2, 80}
    assert split == {81, 82, 83, 80, 1, 2, 3}


def test_an_answer_shows_its_steps_and_a_view(described: str) -> None:
    analyst = signed_in("analyst")
    analyst.post(f"{CASE_URL}/investigate")
    work(described)
    analyst.post(f"{CASE_URL}/questions", json={"question": "How many alerts are there?"})
    waiting = analyst.get(f"{CASE_URL}/questions").json()[0]
    assert waiting["steps"] == [] and waiting["view"] is None
    work(described)
    answered = analyst.get(f"{CASE_URL}/questions").json()[0]
    assert answered["status"] == "answered" and answered["steps"]
    assert bool(answered["view"]) == bool(answered["evidence"])


def test_results_are_totals_and_need_the_right_role(described: str) -> None:
    results = signed_in("manager").get("/results").json()
    assert results["models"] == [] and results["decisions"]["total"] == 0
    for path in ("/overview", "/counts", "/results", "/runs", f"{CASE_URL}/run"):
        assert signed_in("admin").get(path).status_code == 403, path
        stranger = TestClient(site.app, base_url="https://localhost")
        assert stranger.get(f"/api{path}").status_code == 401


def test_the_website_opens_on_every_address(
    db: str,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(site, "FILES", tmp_path)
    browser = TestClient(site.app, base_url="https://localhost")
    assert browser.get("/cases/1").status_code == 503
    (tmp_path / "index.html").write_text("<title>Spur</title>")
    for path in ("/", "/cases/1/evidence/held", "/../secret"):
        answer = browser.get(path)
        assert "<title>Spur</title>" in answer.text
        assert "frame-ancestors 'none'" in answer.headers["content-security-policy"]
    assert browser.get("/api/health").json()["status"] == "ok"
    assert browser.get("/api/nothing").status_code == 404
    assert browser.get("/", headers={"Host": "evil.example"}).status_code == 400


def test_the_types_of_the_website_are_up_to_date() -> None:
    """If this fails, run the two commands for a changed API in docs/run.md again."""
    saved = Path(__file__).parents[1] / "frontend" / "openapi.json"
    assert json.loads(saved.read_text(encoding="utf-8")) == json.loads(schema.description())
