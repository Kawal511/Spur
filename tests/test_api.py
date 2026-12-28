import pytest
from fastapi.testclient import TestClient

from spur.api.main import app

client = TestClient(app)


def test_health_when_the_database_works(loaded: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPUR_DB_NAME", loaded)
    response = client.get("/health")
    assert (response.status_code, response.json()["status"]) == (200, "ok")


def test_health_when_the_database_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPUR_DB_PORT", "1")
    response = client.get("/health")
    assert (response.status_code, response.json()["status"]) == (503, "unavailable")
    assert "password" not in response.text.lower()
