from pathlib import Path

import duckdb
import pytest

from conftest import FAN_IN, NORMAL, write_dataset
from data_tools import load, synthetic
from spur.db.connection import connect


def test_accounts_join_despite_leading_zeros_and_shared_numbers(loaded: str) -> None:
    with connect("app", loaded) as conn:
        rows = conn.execute(
            """SELECT t.transaction_id, f.entity_id, d.entity_id, t.in_main_period
               FROM core.transactions t
               JOIN core.accounts f ON f.account_id = t.from_account_id
               JOIN core.accounts d ON d.account_id = t.to_account_id ORDER BY 1"""
        ).fetchall()
    assert rows == [
        (1, "E1", "E1", True),
        (2, "E2", "E3", True),
        (3, "E1", "E3", True),
        (4, "E1", "E4", True),
        (5, "E4", "E3", False),
    ]


def test_paid_and_received_amounts_are_not_swapped(loaded: str) -> None:
    with connect("app", loaded) as conn:
        row = conn.execute(
            """SELECT amount_paid::text, paid_currency, amount_received::text, received_currency
               FROM core.transactions WHERE transaction_id = 3"""
        ).fetchone()
    assert row == ("7.500000", "US Dollar", "0.000001", "Bitcoin")


def test_ids_do_not_follow_the_source_order(test_db: str, tmp_path: Path) -> None:
    """Twenty payments in one minute, laundering first: the IDs must mix them."""
    rows = [f"2022/09/01 10:00,010,A2,0020,A1,{n}.00,Euro,{n}.00,Euro,ACH,1" for n in range(1, 11)]
    rows += [row[:-1].replace("Euro", "Yen") + "0" for row in rows]
    data = write_dataset(tmp_path / "raw", rows, rows[:1])
    with duckdb.connect() as duck:
        load.build_tables(duck, data)
        first_half = duck.execute(
            """SELECT count(*) FROM ground_truth.laundering_transactions
               WHERE transaction_id <= 10"""
        ).fetchone()[0]
    assert 2 <= first_half <= 8


def test_labels_and_schemes_are_stored_separately(loaded: str) -> None:
    with connect("pipeline", loaded) as conn:
        labels = conn.execute(
            "SELECT transaction_id FROM ground_truth.laundering_transactions ORDER BY 1"
        ).fetchall()
        members = conn.execute(
            """SELECT s.pattern, count(*) FROM ground_truth.schemes s
               JOIN ground_truth.scheme_transactions USING (scheme_id) GROUP BY 1"""
        ).fetchall()
    assert labels == [(2,), (5,)]
    assert members == [("FAN-IN", 2)]


def test_processed_parquet_has_no_label(loaded: str, output_dir: Path) -> None:
    path = (output_dir / "processed/transactions.parquet").as_posix()
    columns = duckdb.read_parquet(path).columns
    assert "transaction_id" in columns
    assert not [name for name in columns if "launder" in name or "scheme" in name]


def test_indexes_and_foreign_keys_return_after_loading(loaded: str) -> None:
    with connect("owner", loaded) as conn:
        found = conn.execute(
            """SELECT (SELECT count(*) FROM pg_index
                       WHERE indrelid = 'core.transactions'::regclass),
                      (SELECT count(*) FROM pg_constraint
                       WHERE conrelid = 'core.transactions'::regclass AND contype = 'f')"""
        ).fetchone()
    assert found == (3, 2)


def test_unchanged_files_are_not_loaded_twice(
    loaded: str, dataset: load.Dataset, tmp_path: Path
) -> None:
    assert load.load(dataset, tmp_path / "out", loaded) is False


@pytest.mark.parametrize(
    ("transactions", "patterns", "message"),
    [
        (
            [NORMAL[0].replace("010,A1,010", "099,A1,010", 1), *FAN_IN],
            FAN_IN,
            "without a known account",
        ),
        ([*NORMAL, *FAN_IN], [FAN_IN[0].replace("100.00", "101.00")], "pattern rows"),
        ([NORMAL[0].replace("5.00", "-5.00"), *FAN_IN], FAN_IN, "not positive"),
    ],
)
def test_bad_data_is_refused_and_old_data_is_kept(
    loaded: str, tmp_path: Path, transactions: list[str], patterns: list[str], message: str
) -> None:
    bad = write_dataset(tmp_path / "bad", transactions, patterns)
    with pytest.raises(load.DataError, match=message):
        load.load(bad, tmp_path / "out", loaded)
    with connect("app", loaded) as conn:
        assert conn.execute("SELECT count(*) FROM core.transactions").fetchone() == (5,)


def test_a_forced_reload_replaces_everything(
    loaded: str, dataset: load.Dataset, output_dir: Path
) -> None:
    assert load.load(dataset, output_dir, loaded, force=True) is True
    with connect("pipeline", loaded) as conn:
        assert conn.execute("SELECT count(*) FROM ground_truth.schemes").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM core.payment_notes").fetchone() == (0,)
    synthetic.generate(loaded)


def test_changed_columns_are_refused(test_db: str, tmp_path: Path) -> None:
    dataset = write_dataset(tmp_path, [*NORMAL, *FAN_IN], FAN_IN)
    text = dataset.accounts.read_text().replace("Bank ID", "Bank Code", 1)
    dataset.accounts.write_text(text)
    with pytest.raises(load.DataError, match="unexpected columns"):
        load.load(dataset, tmp_path / "out", test_db, force=True)
