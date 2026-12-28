"""Compare the SQL features with a slow, separate Python version, and look for future leaks."""

import math
import random
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ml import features

START = datetime(2022, 9, 1)
Row = dict[str, object]


def random_transactions(count: int = 500) -> list[Row]:
    """Few accounts and few distinct minutes, so ties, repeats and self-transfers are common."""
    rng = random.Random(7)  # noqa: S311
    minutes = sorted(rng.choices(range(0, 4320, 9), k=count))
    return [
        {
            "transaction_id": number,
            "occurred_at": START + timedelta(minutes=minute),
            "from_account_id": rng.randint(1, 12),
            "to_account_id": rng.randint(1, 12),
            "amount_paid": round(rng.uniform(1, 5000), 2),
            "paid_currency": rng.choice(["US Dollar", "Euro", "Rupee"]),
            "received_currency": "US Dollar",
            "payment_format": rng.choice(features.FORMATS),
        }
        for number, minute in enumerate(minutes, start=1)
    ]


def build(rows: list[Row], folder: Path) -> list[Row]:
    folder.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), folder / "transactions.parquet")
    accounts = [{"account_id": i, "bank_id": i % 3, "entity_id": f"E{i % 5}"} for i in range(1, 13)]
    pq.write_table(pa.Table.from_pylist(accounts), folder / "accounts.parquet")
    output = folder / "features.parquet"
    features.build(folder / "transactions.parquet", folder / "accounts.parquet", output)
    return pq.read_table(output).to_pylist()


@pytest.fixture(scope="module")
def rows() -> list[Row]:
    return random_transactions()


@pytest.fixture(scope="module")
def built(rows: list[Row], tmp_path_factory: pytest.TempPathFactory) -> list[Row]:
    return build(rows, tmp_path_factory.mktemp("features"))


def usd(row: Row) -> float:
    return row["amount_paid"] / features.UNITS_PER_USD[row["paid_currency"]]


def history(rows: list[Row], account: int, now: datetime) -> Row:
    """Everything known about an account strictly before a moment, by plain filtering."""
    past = [
        r for r in rows if r["occurred_at"] < now and r["from_account_id"] != r["to_account_id"]
    ]
    day = [r for r in past if r["occurred_at"] >= now - timedelta(hours=24)]
    sent = [r for r in past if r["from_account_id"] == account]
    received = [r for r in past if r["to_account_id"] == account]
    sent_day = [r for r in day if r["from_account_id"] == account]
    received_day = [r for r in day if r["to_account_id"] == account]
    older_receivers = {r["to_account_id"] for r in sent if r not in sent_day}
    older_senders = {r["from_account_id"] for r in received if r not in received_day}

    def hours(items: list[Row]) -> float | None:
        return (now - items[-1]["occurred_at"]).total_seconds() / 3600 if items else None

    paid_in = sum(map(usd, received_day))
    return {
        "out_24h": len(sent_day),
        "in_24h": len(received_day),
        "out_usd_24h": sum(map(usd, sent_day)),
        "in_usd_24h": paid_in,
        "out_all": len(sent),
        "in_all": len(received),
        "new_receivers_24h": len({r["to_account_id"] for r in sent_day} - older_receivers),
        "new_senders_24h": len({r["from_account_id"] for r in received_day} - older_senders),
        "receivers_all": len({r["to_account_id"] for r in sent}),
        "senders_all": len({r["from_account_id"] for r in received}),
        "hours_since_out": hours(sent),
        "hours_since_in": hours(received),
        "out_in_ratio_24h": sum(map(usd, sent_day)) / paid_in if paid_in else None,
        "own_24h": sum(
            r["from_account_id"] == r["to_account_id"] == account
            and now - timedelta(hours=24) <= r["occurred_at"] < now
            for r in rows
        ),
        "ach_out_24h": sum(r["payment_format"] == "ACH" for r in sent_day),
        "ach_in_24h": sum(r["payment_format"] == "ACH" for r in received_day),
    }


def neighbours(rows: list[Row], account: int, now: datetime) -> Row:
    def count(other: int, moment: datetime, side: str) -> int:
        return sum(
            r[side] == other
            and r["from_account_id"] != r["to_account_id"]
            and moment - timedelta(hours=24) <= r["occurred_at"] < moment
            for r in rows
        )

    day = [
        r
        for r in rows
        if now - timedelta(hours=24) <= r["occurred_at"] < now
        and r["from_account_id"] != r["to_account_id"]
    ]
    payers = [
        (r["from_account_id"], r["occurred_at"]) for r in day if r["to_account_id"] == account
    ]
    payees = [
        (r["to_account_id"], r["occurred_at"]) for r in day if r["from_account_id"] == account
    ]
    return {
        "payer_in_24h": sum(count(a, at, "to_account_id") for a, at in payers),
        "payer_out_24h": max((count(a, at, "from_account_id") for a, at in payers), default=0),
        "payee_in_24h": max((count(a, at, "to_account_id") for a, at in payees), default=0),
    }


def same(found: float | None, expected: float | None) -> bool:
    if found is None or expected is None:
        return found is None and expected is None
    return math.isclose(found, expected, rel_tol=1e-3, abs_tol=0.02)


@pytest.mark.parametrize(("side", "column"), [("s", "from_account_id"), ("r", "to_account_id")])
@pytest.mark.parametrize("oracle", [history, neighbours])
def test_account_features_match_a_plain_python_version(
    rows: list[Row], built: list[Row], side: str, column: str, oracle: Callable[..., Row]
) -> None:
    checked = 0
    for row, result in list(zip(rows, built, strict=True))[::5]:
        for name, expected in oracle(rows, row[column], row["occurred_at"]).items():
            found = result[f"{side}_{name}"]
            assert same(found, expected), (row["transaction_id"], side, name, found, expected)
            checked += 1
    assert checked >= 300


def test_pair_features_match_a_plain_python_version(rows: list[Row], built: list[Row]) -> None:
    for row, result in zip(rows, built, strict=True):
        sender, receiver = row["from_account_id"], row["to_account_id"]
        if sender == receiver:
            assert result["pair_before"] is None and result["reverse_before"] == 0
            continue
        past = [r for r in rows if r["occurred_at"] < row["occurred_at"]]
        pairs = [(r["from_account_id"], r["to_account_id"]) for r in past]
        assert result["pair_before"] == pairs.count((sender, receiver))
        assert result["reverse_before"] == pairs.count((receiver, sender))


@pytest.mark.parametrize("kept", [100, 250, 400])
def test_deleting_the_future_changes_nothing(
    rows: list[Row], built: list[Row], tmp_path: Path, kept: int
) -> None:
    assert build(rows[:kept], tmp_path) == built[:kept]


def test_every_feature_has_a_readable_reason() -> None:
    assert len(set(features.NAMES)) == len(features.NAMES)
    for name in features.NAMES:
        text = features.explain(name, 1.0)
        assert text and "{" not in text
    assert features.explain("amount_usd_log", math.log(5001)) == "Payment of about USD 5,000"
    assert features.explain("is_cheque", 0) is None
    assert features.explain("pair_before", 0) == "First payment from this sender to this receiver"
    assert features.explain("pair_before", 1).endswith("1 time before")


@pytest.mark.full_data
def test_deleting_the_real_future_changes_nothing(tmp_path: Path) -> None:
    """Rebuild days 1 and 2 alone, and compare every value with the full build."""
    source = Path("data/processed/transactions.parquet")
    full = Path("data/processed/features.parquet")
    if not (source.exists() and full.exists()):
        pytest.skip("The full features are not built")
    cut, output = tmp_path / "cut.parquet", tmp_path / "features.parquet"
    duckdb.sql(
        f"""COPY (SELECT * FROM '{source.as_posix()}' WHERE occurred_at < '2022-09-03')
            TO '{cut.as_posix()}' (FORMAT parquet)"""  # noqa: S608
    )
    features.build(cut, Path("data/processed/accounts.parquet"), output)
    ids = f"SELECT transaction_id FROM '{output.as_posix()}'"  # noqa: S608
    different = duckdb.execute(
        f"""SELECT count(*) FROM (
                (SELECT * FROM '{full.as_posix()}' WHERE transaction_id IN ({ids}))
                EXCEPT ALL SELECT * FROM '{output.as_posix()}')"""  # noqa: S608
    ).fetchone()[0]
    total = duckdb.execute(f"SELECT count(*) FROM ({ids})").fetchone()[0]  # noqa: S608
    assert total == 1_869_370
    assert different == 0
