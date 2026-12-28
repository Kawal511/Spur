"""The daily snapshots must match plain counting and must not change when later payments change."""

from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

pytest.importorskip("igraph", reason="The experiments dependency group is not installed")

from ml import network  # noqa: E402
from ml.features import FORMATS  # noqa: E402

COUNT = 600


def make_rows(seed: int = 5) -> list[dict]:
    rng = np.random.default_rng(seed)
    minutes = np.sort(rng.integers(0, 3 * 1440, COUNT))
    return [
        {
            "transaction_id": i + 1,
            "occurred_at": datetime(2022, 9, 1) + timedelta(minutes=int(minutes[i])),
            "from_account_id": int(rng.integers(1, 40)), "to_account_id": int(rng.integers(1, 40)),
            "amount_paid": float(rng.integers(1, 5000)), "paid_currency": "US Dollar",
            "received_currency": "US Dollar", "payment_format": str(rng.choice(FORMATS)),
        }
        for i in range(COUNT)
    ]  # fmt: skip


def build(rows: list[dict], folder: Path, day: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), folder / "transactions.parquet")
    accounts = [{"account_id": i, "bank_id": i % 4} for i in range(1, 40)]
    pq.write_table(pa.Table.from_pylist(accounts), folder / "accounts.parquet")
    with duckdb.connect() as duck:
        network.load_payments(duck, folder / "transactions.parquet", folder / "accounts.parquet")
        network.snapshot(duck, day, 3, folder)


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    return make_rows()


@pytest.fixture(scope="module")
def built(rows: list[dict], tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("network")
    build(rows, folder, 2)
    return folder


def test_accounts_and_pairs_match_plain_counting(rows: list[dict], built: Path) -> None:
    close = datetime(2022, 9, 3)
    edges: dict[tuple[int, int], float] = {}
    for row in rows:
        pair = row["from_account_id"], row["to_account_id"]
        if row["occurred_at"] < close and pair[0] != pair[1]:
            edges[pair] = edges.get(pair, 0) + row["amount_paid"]
    for found in pq.read_table(built / "accounts_2.parquet").to_pylist():
        paid = {r: usd for (s, r), usd in edges.items() if s == found["a"]}
        assert (found["o_people"] or 0) == len(paid)
        assert (found["o_usd"] or 0) == pytest.approx(sum(paid.values()), rel=1e-4)
    pairs = pq.read_table(built / "pairs_3_0.parquet").to_pylist()
    assert pairs
    for found in pairs:
        s, r = found["s"], found["r"]
        middle = {m for m in range(1, 40) if (s, m) in edges and (m, r) in edges}
        back = {m for m in range(1, 40) if (r, m) in edges and (m, s) in edges}
        assert (found["p_through"], found["p_back"]) == (len(middle), len(back))


def test_changing_later_payments_changes_nothing(
    rows: list[dict], built: Path, tmp_path: Path
) -> None:
    """The last day is replaced by other payments. Day 2's snapshot must stay the same."""
    close = datetime(2022, 9, 3)
    other = [row for row in make_rows(99) if row["occurred_at"] >= close]
    build([row for row in rows if row["occurred_at"] < close] + other, tmp_path, 2)
    before = pq.read_table(built / "accounts_2.parquet").to_pydict()
    after = pq.read_table(tmp_path / "accounts_2.parquet").to_pydict()
    for name, values in before.items():
        np.testing.assert_allclose(
            np.array(values, float), np.array(after[name], float), rtol=1e-4, atol=1e-3
        )
