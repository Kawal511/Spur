import re
from pathlib import Path

import pytest
from psycopg import errors

from spur.db.connection import Role, connect

LABEL_TABLES = [
    "laundering_transactions", "schemes", "scheme_transactions", "watchlist_matches",
]  # fmt: skip


@pytest.mark.parametrize("role", ["app", "agent", "synth"])
@pytest.mark.parametrize("table", LABEL_TABLES)
def test_only_the_pipeline_can_read_labels(loaded: str, role: Role, table: str) -> None:
    query = f"SELECT count(*) FROM ground_truth.{table}"  # noqa: S608
    with connect("pipeline", loaded) as conn:
        assert conn.execute(query).fetchone()[0] > 0
    with connect(role, loaded) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(query)


@pytest.mark.parametrize("role", ["app", "agent", "pipeline", "synth"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE core.transactions SET amount_paid = 1",
        "DELETE FROM core.transactions",
        "CREATE TABLE core.copied (id integer)",
        "SET ROLE spur_owner",
    ],
)
def test_limited_roles_cannot_change_source_records(
    loaded: str, role: Role, statement: str
) -> None:
    with connect(role, loaded) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute(statement)


@pytest.mark.parametrize(
    ("service", "passwords"),
    [("api", {"SPUR_APP_PASSWORD"}), ("worker", {"SPUR_APP_PASSWORD", "SPUR_AGENT_PASSWORD"})],
)
def test_containers_get_no_other_password_and_no_files(service: str, passwords: set[str]) -> None:
    compose = Path("compose.yaml").read_text(encoding="utf-8").replace("\nvolumes:", "\n  end:")
    part = re.split(r"\n  \w+:\n", compose.split(f"\n  {service}:\n", 1)[1])[0]
    assert set(re.findall(r"SPUR_\w+_PASSWORD(?=:)", part)) == passwords
    assert "volumes:" not in part


def test_alerts_can_be_read_but_not_changed(loaded: str) -> None:
    with connect("pipeline", loaded) as conn:
        conn.execute(
            """INSERT INTO ops.model_versions
               VALUES ('test', 'xgboost', now(), 'x', 0.5, '{}', '{}')
               ON CONFLICT DO NOTHING"""
        )
        conn.execute(
            """INSERT INTO ops.alerts (model_version, transaction_id, score, reasons)
               VALUES ('test', 2, 0.9, '[]') ON CONFLICT DO NOTHING"""
        )
    for role in ("app", "agent"):
        with connect(role, loaded) as conn:
            assert conn.execute("SELECT count(*) FROM ops.alerts").fetchone() == (1,)
            with pytest.raises(errors.InsufficientPrivilege):
                conn.execute("UPDATE ops.alerts SET score = 0")
    with connect("agent", loaded) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT metrics FROM ops.model_versions")
