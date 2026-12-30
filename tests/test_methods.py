from collections.abc import Iterator
from typing import Any
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import story
from spur.agents.methods import (
    BLIND_SPOTS,
    MAX_CARDS,
    METHODS,
    fitting_methods,
    short_card,
)
from spur.api import access, passwords
from spur.api.main import app
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.fake import FakeModel
from spur.verification.claims import LedgerEntry
from spur.worker import Worker

PASSWORD = "correct horse battery"  # noqa: S105
GUIDE_URL = f"/cases/{story.CASE}/guide"
OFFICIAL_SITES = {
    "bsaaml.ffiec.gov",
    "www.fatf-gafi.org",
    "apgml.org",
    "rm.coe.int",
    "www.mas.gov.sg",
}
ACCOUNT = {"account": "A-1"}
FAST = {"senders": 2, "about_usd_in": 200_000, "percent_of_received_sent_on_within_24h": 95.0}
SLOW = FAST | {"percent_of_received_sent_on_within_24h": 20.0}
MICRO_COMPANY = {"owner_type": "Corporation", "size_band": "micro", "sector": "Consulting"}


def call(
    tool: str,
    facts: dict[str, Any],
    inputs: dict[str, Any] | None = None,
    rows: dict[str, Any] | None = None,
) -> LedgerEntry:
    if inputs is None:
        inputs = ACCOUNT if tool in ("money_trail", "account_history", "customer_profile") else {}
    return LedgerEntry(number=1, tool=tool, inputs=inputs, facts=facts, records=[], rows=rows or {})


def keys(*ledger: LedgerEntry) -> list[str]:
    return [method.key for method in fitting_methods(list(ledger))]


def test_cards_are_complete_and_have_official_sources() -> None:
    assert len({method.key for method in METHODS}) == len(METHODS) == 10
    for method in METHODS:
        assert all(vars(method).values()), method.key
        address = urlparse(method.source_url)
        assert address.scheme == "https" and address.hostname in OFFICIAL_SITES, method.key
    assert len({name for name, _ in BLIND_SPOTS}) == len(BLIND_SPOTS) == 6


def test_short_cards_stay_short() -> None:
    for method in METHODS:
        card = short_card(method)
        assert set(card) == {"name", "signs", "innocent", "not_shown"}
        assert sum(map(len, card.values())) <= 400, method.key
        assert "http" not in str(card)


def test_structuring_is_described_as_neutral() -> None:
    card = next(method for method in METHODS if method.key == "structuring")
    assert "Neutral" in short_card(card)["signs"]


def test_ordinary_evidence_selects_nothing() -> None:
    history = {
        "payments_in_before": 10, "payments_out_before": 10, "payments_in_since": 2,
        "payments_out_since": 2, "about_usd_in_since": 5_000, "cash_payments": 2,
        "payments_just_under_10000_usd": 1, "quiet_days_before_alert": 0.5,
    }  # fmt: skip
    assert keys() == []
    assert keys(
        call("account_history", history),
        call("money_trail", SLOW),
        call("find_patterns", {"shapes_found": 1, "fan_in_size": 9}),
        call("find_relays", {"relays": 0}),
        call("check_watchlist", {"owners_checked": 3, "possible_matches": 0}),
        call("customer_profile", MICRO_COMPANY),
    ) == []  # fmt: skip


@pytest.mark.parametrize("sector", ["Hospitality", "Jewellery", "Import and Export"])
def test_a_sector_alone_selects_nothing(sector: str) -> None:
    assert keys(call("customer_profile", MICRO_COMPANY | {"sector": sector})) == []


@pytest.mark.parametrize(
    ("expected", "ledger"),
    [
        ("listed_people", [call("check_watchlist", {"possible_matches": 1})]),
        ("round_tripping", [call("find_patterns", {"shapes_found": 1, "cycle_size": 3})]),
        ("mules", [call("money_trail", FAST | {"senders": 5})]),
        ("shell_companies", [call("money_trail", FAST), call("customer_profile", MICRO_COMPANY)]),
        ("professional_networks", [call("find_patterns", {"chain_size": 3, "bipartite_size": 2})]),
        (
            "professional_networks",
            [call("find_patterns", {"chain_size": 3}), call("find_relays", {"relays": 1})],
        ),
        (
            "sleeping_account",
            [
                call(
                    "account_history", {"quiet_days_before_alert": 3, "about_usd_out_since": 10_000}
                )
            ],
        ),
        (
            "crypto",
            [call("list_payments", {}, rows={"payments": [{"type": "Bitcoin", "alert": True}]})],
        ),
        (
            "cash_businesses",
            [
                call("account_history", {"cash_payments": 6, "payments_in_before": 12}),
                call("customer_profile", {"owner_type": "Sole Proprietorship"}),
            ],
        ),
        ("pass_through", [call("money_trail", FAST)]),
        ("pass_through", [call("find_relays", {"relays": 1})]),
        ("structuring", [call("account_history", {"payments_just_under_10000_usd": 3})]),
    ],
)
def test_each_sign_selects_its_card(expected: str, ledger: list[LedgerEntry]) -> None:
    assert keys(*ledger)[0] == expected


@pytest.mark.parametrize(
    ("unexpected", "ledger"),
    [
        (
            "mules",
            [
                call("money_trail", FAST | {"senders": 50}),
                call("customer_profile", {"owner_type": "Corporation", "size_band": "large"}),
            ],
        ),
        (
            "mules",
            [
                call("money_trail", SLOW | {"senders": 50}, {"account": "A-1"}),
                call("money_trail", FAST, {"account": "A-2"}),
            ],
        ),
        ("shell_companies", [call("money_trail", SLOW), call("customer_profile", MICRO_COMPANY)]),
        ("professional_networks", [call("find_patterns", {"chain_size": 3})]),
        ("sleeping_account", [call("account_history", {"quiet_days_before_alert": 6})]),
        ("crypto", [call("list_payments", {}, rows={"payments": [{"type": "Bitcoin"}]})]),
        (
            "crypto",
            [
                call(
                    "list_payments",
                    {},
                    rows={"payments": [{"note_untrusted": "Bitcoin", "alert": True}]},
                )
            ],
        ),
        (
            "cash_businesses",
            [
                call("account_history", {"cash_payments": 9}),
                call("customer_profile", {"owner_type": "Individual"}),
            ],
        ),
        ("pass_through", [call("money_trail", FAST | {"about_usd_in": 100})]),
    ],
)
def test_half_a_sign_is_not_enough(unexpected: str, ledger: list[LedgerEntry]) -> None:
    assert unexpected not in keys(*ledger)


def test_at_most_three_cards_and_the_most_specific_first() -> None:
    found = keys(
        call("money_trail", FAST | {"senders": 9}),
        call("find_patterns", {"cycle_size": 3, "chain_size": 4}),
        call("check_watchlist", {"possible_matches": 1}),
        call("account_history", {"payments_just_under_10000_usd": 8}),
    )
    assert len(found) == MAX_CARDS
    assert found == ["listed_people", "round_tripping", "mules"]


@pytest.fixture
def db(story_case: int, story_db: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("SPUR_DB_NAME", story_db)
    monkeypatch.setattr(passwords, "COST", 2**4)
    with connect("app", story_db) as conn:
        for role in ("analyst", "manager", "admin"):
            user = access.NewUser(username=f"the-{role}", password=PASSWORD, role=role)
            assert access.create_user(conn, user)
    yield story_db


def signed_in(role: str) -> TestClient:
    client = TestClient(app, base_url="https://testserver")
    answer = client.post("/auth/login", json={"username": f"the-{role}", "password": PASSWORD})
    assert answer.status_code == 200
    client.headers["X-CSRF-Token"] = answer.json()["csrf_token"]
    return client


def test_only_analysts_and_managers_can_read_the_guide(db: str) -> None:
    assert TestClient(app, base_url="https://testserver").get(GUIDE_URL).status_code == 401
    assert signed_in("admin").get(GUIDE_URL).status_code == 403
    assert signed_in("manager").get(GUIDE_URL).status_code == 200
    assert signed_in("analyst").get("/cases/999/guide").status_code == 404


def test_a_case_without_a_run_has_only_blind_spots(db: str) -> None:
    guide = signed_in("analyst").get(GUIDE_URL).json()
    assert guide["methods"] == []
    assert len(guide["blind_spots"]) == 6
    assert "does not say" in guide["note"]


def test_the_guide_follows_the_evidence_of_the_run(db: str) -> None:
    client = signed_in("analyst")
    assert client.post(f"/cases/{story.CASE}/investigate").status_code == 202
    assert Worker(ModelClient([FakeModel()], db), db).work_once()
    answer = client.get(GUIDE_URL)
    methods = answer.json()["methods"]
    assert [method["key"] for method in methods][:2] == ["listed_people", "mules"]
    assert all(method["source_url"].startswith("https://") for method in methods)
    assert not any(word in answer.text.lower() for word in ("ground_truth", "scheme"))
