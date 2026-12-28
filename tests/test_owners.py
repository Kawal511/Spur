"""Check the owner history against plain Python, and check that the future is never used."""

import math
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ml import owners
from test_habits import make_rows, usd

OWNER = {account: f"E{account % 4}" for account in range(1, 15)}


def build(rows: list[dict], folder: Path) -> dict[str, list]:
    start = np.datetime64("2022-09-01T00:00", "us")
    table = {key: [row[key] for row in rows] for key in rows[0] if key != "minute"}
    table["occurred_at"] = np.array([start + np.timedelta64(r["minute"], "m") for r in rows])
    folder.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table(table), folder / "transactions.parquet")
    pq.write_table(
        pa.table({"account_id": list(OWNER), "entity_id": list(OWNER.values())}),
        folder / "accounts.parquet",
    )
    output = folder / "owners.parquet"
    owners.build(folder / "transactions.parquet", folder / "accounts.parquet", output)
    return pq.read_table(output).to_pydict()


def expected(rows: list[dict], row: dict) -> dict[str, float]:
    now = row["minute"]
    past = [
        (x, OWNER[x["from_account_id"]], OWNER[x["to_account_id"]])
        for x in rows
        if x["minute"] < now
    ]
    ends = OWNER[row["from_account_id"]], OWNER[row["to_account_id"]]
    result: dict[str, float] = {}
    for side, me in zip(("so", "ro"), ends, strict=True):
        paying = {x["from_account_id"] for x, s, _ in past if s == me}
        paid = {x["to_account_id"] for x, _, r in past if r == me}
        result |= {
            f"{side}_accounts": len(paying | paid),
            f"{side}_paying": len(paying),
            f"{side}_paid": len(paid),
        }
        for way, mine in (
            ("out", [(x, r) for x, s, r in past if s == me != r]),
            ("in", [(x, s) for x, s, r in past if r == me != s]),
        ):
            day = [x for x, _ in mine if x["minute"] >= now - owners.DAY]
            result |= {
                f"{side}_{way}_all": len(mine),
                f"{side}_{way}_24h": len(day),
                f"{side}_{way}_ach_24h": sum(x["payment_format"] == "ACH" for x in day),
                f"{side}_{way}_owners": len({other for _, other in mine}),
                f"{side}_hours_since_{way}": (
                    (now - mine[-1][0]["minute"]) / 60 if mine else math.nan
                ),
            }
            if way == "out":
                result[f"{side}_out_usd_24h"] = math.log1p(sum(map(usd, day)))
    same = [x for x, s, r in past if (s, r) == ends]
    result["owners_before"] = len(same)
    result["owners_hours_since"] = (now - same[-1]["minute"]) / 60 if same else math.nan
    return result


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    return make_rows()


@pytest.fixture(scope="module")
def built(rows: list[dict], tmp_path_factory: pytest.TempPathFactory) -> dict[str, list]:
    return build(rows, tmp_path_factory.mktemp("owners"))


def test_every_feature_matches_plain_python(rows: list[dict], built: dict[str, list]) -> None:
    for position in range(0, len(rows), 5):
        answer = expected(rows, rows[position])
        assert set(answer) == set(owners.NAMES)
        for name, value in answer.items():
            found = built[name][position]
            both_missing = math.isnan(found) and math.isnan(value)
            assert both_missing or math.isclose(found, value, rel_tol=1e-3, abs_tol=2e-3), name


def test_deleting_the_future_changes_nothing(
    rows: list[dict], built: dict[str, list], tmp_path: Path
) -> None:
    cut = rows[len(rows) // 2]["minute"]
    kept = [row for row in rows if row["minute"] <= cut]
    early = build(kept, tmp_path)
    for name in owners.NAMES:
        np.testing.assert_allclose(early[name], built[name][: len(kept)], rtol=1e-4, atol=1e-4)


def test_reasons_are_readable() -> None:
    for name in owners.NAMES:
        text = owners.explain(name, 3.0)
        assert text and "{" not in text
