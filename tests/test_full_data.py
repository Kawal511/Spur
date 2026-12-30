"""Checks on the real HI-Small load. Expected numbers were measured from the raw files."""

from itertools import islice
from pathlib import Path

import duckdb
import pytest
from psycopg import errors

from data_tools import load
from spur.db.connection import connect

pytestmark = pytest.mark.full_data


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        ("core.banks", 30_470),
        ("core.entities", 166_207),
        ("core.accounts", 518_581),
        ("core.transactions", 5_078_345),
        ("core.transactions WHERE NOT in_main_period", 1_108),
        ("core.entity_profiles", 166_207),
        ("core.watchlist", 290),
        ("ground_truth.laundering_transactions", 5_177),
        ("ground_truth.schemes", 370),
        ("ground_truth.scheme_transactions", 3_209),
        ("ground_truth.watchlist_matches", 50),
    ],
)
def test_row_counts(full_db: str, table: str, expected: int) -> None:
    with connect("pipeline", full_db) as conn:
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (expected,)  # noqa: S608


def test_transactions_match_source_lines(full_db: str) -> None:
    """Compare rows spread through the file, field by field, with the original text."""
    source = Path("data/raw/HI-Small_Trans.csv")
    link = Path("data/restricted/source_rows.parquet")
    if not (source.exists() and link.exists()):
        pytest.skip("Raw files are not on this machine")
    step = 250_000
    with source.open(encoding="utf-8") as handle:
        lines = {1 + i * step: line for i, line in enumerate(islice(handle, 1, None, step))}
    with duckdb.connect() as duck:
        query = "SELECT transaction_id, source_row FROM read_parquet(?) WHERE source_row % ? = 1"
        ids = dict(duck.execute(query, [link.as_posix(), step]).fetchall())
    with connect("app", full_db) as conn:
        rows = conn.execute(
            """SELECT t.transaction_id, to_char(t.occurred_at, 'YYYY/MM/DD HH24:MI'), f.bank_id,
                      f.account_number, d.bank_id, d.account_number, t.amount_received,
                      t.received_currency, t.amount_paid, t.paid_currency, t.payment_format
               FROM core.transactions t
               JOIN core.accounts f ON f.account_id = t.from_account_id
               JOIN core.accounts d ON d.account_id = t.to_account_id
               WHERE t.transaction_id = ANY(%s)""",
            (list(ids),),
        ).fetchall()
    assert len(rows) == len(lines) == 21
    for number, *stored in rows:
        original = lines[ids[number]].strip().split(",")[:-1]
        for position, value in enumerate(stored):
            numeric = position in (1, 3, 5, 7)
            expected = original[position]
            assert (float(value) == float(expected)) if numeric else (value == expected)


def test_ids_do_not_reveal_laundering(full_db: str) -> None:
    """In the source order, about half of each day's laundering is in the first 1% of rows."""
    with connect("pipeline", full_db) as conn:
        share = conn.execute(
            """SELECT avg((place < 0.01)::int)::float FROM (
                   SELECT transaction_id, percent_rank() OVER (
                       PARTITION BY occurred_at::date ORDER BY transaction_id) AS place
                   FROM core.transactions WHERE in_main_period) ranked
               JOIN ground_truth.laundering_transactions USING (transaction_id)"""
        ).fetchone()[0]
    assert share < 0.02


def test_the_loaded_files_are_the_files_on_disk(full_db: str) -> None:
    data = load.hi_small()
    if not all(path.exists() for path in data.files):
        pytest.skip("Raw files are not on this machine")
    with connect("app", full_db) as conn:
        stored = dict(conn.execute("SELECT file_name, sha256 FROM core.data_loads").fetchall())
    assert stored == {path.name: load.sha256(path) for path in data.files}


def test_the_app_cannot_read_the_real_labels(full_db: str) -> None:
    with connect("app", full_db) as conn, pytest.raises(errors.InsufficientPrivilege):
        conn.execute("SELECT 1 FROM ground_truth.laundering_transactions")


@pytest.mark.full_data
def test_every_alert_is_in_exactly_one_case(full_db: str) -> None:
    with connect("app", full_db) as conn:
        version = conn.execute(
            "SELECT model_version FROM ops.cases ORDER BY case_id DESC LIMIT 1"
        ).fetchone()
        if version is None:
            pytest.skip("The cases are not built")
        alerts, placed, largest = conn.execute(
            """SELECT (SELECT count(*) FROM ops.alerts WHERE model_version = %(v)s),
                      (SELECT count(*) FROM ops.case_alerts JOIN ops.cases USING (case_id)
                       WHERE model_version = %(v)s),
                      (SELECT max(n) FROM (SELECT count(*) AS n FROM ops.case_accounts
                       GROUP BY case_id) AS sizes)""",
            {"v": version[0]},
        ).fetchone()
    assert alerts == placed
    assert largest <= 50
