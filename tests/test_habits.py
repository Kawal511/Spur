"""Compare the array version with slow, plain Python, and check that the future is never used."""

import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ml import habits
from ml.features import FORMATS, UNITS_PER_USD

COUNT = 700
KINDS, CURRENCIES = FORMATS[:3], ["US Dollar", "Euro"]


def make_rows() -> list[dict]:
    """Few accounts, minutes and amounts, so ties, repeats and own transfers are common."""
    rng = np.random.default_rng(11)
    minutes = np.sort(rng.integers(0, 900, COUNT) * 9)
    return [
        {
            "transaction_id": i + 1, "minute": int(minutes[i]),
            "from_account_id": int(rng.integers(1, 15)), "to_account_id": int(rng.integers(1, 15)),
            "amount_paid": float(rng.choice([10, 10.5, 200, 205, 4000])),
            "paid_currency": str(rng.choice(CURRENCIES)), "payment_format": str(rng.choice(KINDS)),
        }
        for i in range(COUNT)
    ]  # fmt: skip


def build(rows: list[dict], folder: Path) -> dict[str, list]:
    start = np.datetime64("2022-09-01T00:00", "us")
    table = {key: [row[key] for row in rows] for key in rows[0] if key != "minute"}
    table["occurred_at"] = np.array([start + np.timedelta64(r["minute"], "m") for r in rows])
    folder.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(table), folder / "transactions.parquet")
    habits.build(folder / "transactions.parquet", folder / "habits.parquet")
    return pq.read_table(folder / "habits.parquet").to_pydict()


def usd(row: dict) -> float:
    return row["amount_paid"] / UNITS_PER_USD[row["paid_currency"]]


def expected(rows: list[dict], row: dict) -> dict[str, float]:
    s, r, now, size = row["from_account_id"], row["to_account_id"], row["minute"], usd(row)
    past = [x for x in rows if x["minute"] < now]
    moved = [x for x in past if x["from_account_id"] != x["to_account_id"]]

    def latest(side: str, account: int) -> list[dict]:
        mine = [x for x in moved if x[side] == account][-habits.RECENT :]
        return [x for x in mine if x["minute"] >= now - habits.TWO_DAYS]

    def gaps(items: list[dict]) -> list[float]:
        return [abs(math.log1p(usd(x)) - math.log1p(size)) for x in items]

    def top(items: list[dict]) -> float:
        return max(map(usd, items)) / sum(map(usd, items)) if items else 0.0

    def reached(item: dict) -> float:
        payer, at = item["from_account_id"], item["minute"]
        return sum(
            usd(x) for x in moved
            if x["to_account_id"] == payer and at - habits.TWO_DAYS <= x["minute"] < at
        )  # fmt: skip

    result = {}
    for name, side, account in (("s", "from_account_id", s), ("r", "to_account_id", r)):
        for column, key in (("type", "payment_format"), ("currency", "paid_currency")):
            result[f"{name}_same_{column}"] = sum(
                x[side] == account and x[key] == row[key] for x in past
            )
        kept = sum(usd(x) for x in moved if x["to_account_id"] == account)
        kept -= sum(usd(x) for x in moved if x["from_account_id"] == account)
        result[f"{name}_balance"] = math.copysign(math.log1p(abs(kept)), kept)
        result[f"{name}_part_of_balance"] = size / kept if kept > 0.005 else math.nan
    s_in, s_out = latest("to_account_id", s), latest("from_account_id", s)
    r_in, r_out = latest("to_account_id", r), latest("from_account_id", r)
    return result | {
        "s_match_in": min(gaps(s_in), default=habits.NOTHING_ALIKE),
        "s_alike_in": sum(g < habits.SIMILAR for g in gaps(s_in)),
        "s_repeats": sum(g < habits.SAME for g in gaps(s_out)),
        "r_repeats": sum(g < habits.SAME for g in gaps(r_in)),
        "r_match_out": min(gaps(r_out), default=habits.NOTHING_ALIKE),
        "s_two_step_flow": math.log1p(sum(min(reached(x), usd(x)) for x in s_in)),
        "s_relay_payers": sum(reached(x) > 0.005 for x in s_in),
        "s_top_payer_share": top(s_in),
        "s_top_payee_share": top(s_out),
    }


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    return make_rows()


@pytest.fixture(scope="module")
def built(rows: list[dict], tmp_path_factory: pytest.TempPathFactory) -> dict[str, list]:
    return build(rows, tmp_path_factory.mktemp("habits"))


def test_every_feature_matches_plain_python(rows: list[dict], built: dict[str, list]) -> None:
    for position in range(0, COUNT, 5):
        for name, value in expected(rows, rows[position]).items():
            found = built[name][position]
            both_missing = math.isnan(found) and math.isnan(value)
            assert both_missing or math.isclose(found, value, rel_tol=1e-3, abs_tol=2e-3), (
                name, position, found, value,
            )  # fmt: skip


def test_deleting_the_future_changes_nothing(
    rows: list[dict], built: dict[str, list], tmp_path: Path
) -> None:
    cut = rows[COUNT // 2]["minute"]
    kept = [row for row in rows if row["minute"] <= cut]
    early = build(kept, tmp_path)
    for name in habits.NAMES:
        np.testing.assert_allclose(early[name], built[name][: len(kept)], rtol=1e-4, atol=1e-4)


def test_reasons_are_readable() -> None:
    for name in habits.NAMES:
        text = habits.explain(name, 0.05 if name in ("s_match_in", "r_match_out") else 3.0)
        assert text and "{" not in text
    assert habits.explain("s_match_in", 5.0) is None
    assert habits.explain("s_same_currency", 0) == (
        "First time the sender is seen with this currency"
    )
