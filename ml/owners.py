"""History of the people and companies behind the accounts, using earlier minutes only.

One owner can hold several accounts, so an account can look new while its owner is well known.
A real bank knows this only for its own customers.
"""

import argparse
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ml.features import FORMATS
from ml.habits import SPAN, Payments, read_payments

DAY = 1440
WHO = {"so": "Sender's owner", "ro": "Receiver's owner"}
SIDE_REASONS = {
    "accounts": "{who} has used {v:.0f} accounts so far",
    "paying": "{who} has paid from {v:.0f} accounts so far",
    "paid": "{who} has received money in {v:.0f} accounts so far",
    "out_all": "{who} made {v:.0f} earlier payments across all accounts",
    "out_24h": "{who} made {v:.0f} payments in the previous 24 hours across all accounts",
    "out_ach_24h": "{who} made {v:.0f} ACH payments in the previous 24 hours",
    "out_usd_24h": "{who} paid out about USD {v:,.0f} in the previous 24 hours",
    "out_owners": "{who} has paid {v:.0f} different owners",
    "hours_since_out": "{who} last paid another owner {v:.1f} hours earlier",
    "in_all": "{who} received {v:.0f} earlier payments across all accounts",
    "in_24h": "{who} received {v:.0f} payments in the previous 24 hours across all accounts",
    "in_ach_24h": "{who} received {v:.0f} ACH payments in the previous 24 hours",
    "in_owners": "{who} has been paid by {v:.0f} different owners",
    "hours_since_in": "{who} was last paid by another owner {v:.1f} hours earlier",
}
REASONS = {
    f"{side}_{name}": text.replace("{who}", who)
    for side, who in WHO.items()
    for name, text in SIDE_REASONS.items()
} | {
    "owners_before": "These two owners had paid each other this way {v:.0f} times before",
    "owners_hours_since": "These two owners last did this {v:.1f} hours earlier",
}
NAMES = list(REASONS)


def owner_codes(accounts: Path) -> np.ndarray:
    """An owner number for every account ID."""
    with duckdb.connect() as duck:
        found = duck.execute(
            """SELECT account_id AS a, dense_rank() OVER (ORDER BY entity_id) AS o
               FROM read_parquet(?)""",
            [accounts.as_posix()],
        ).fetchnumpy()
    codes = np.zeros(int(found["a"].max()) + 1, np.int64)
    codes[found["a"]] = found["o"]
    return codes


def first_uses(owner: np.ndarray, account: np.ndarray, minute: np.ndarray) -> np.ndarray:
    """Sorted keys holding the first minute of each owner's accounts."""
    order = np.lexsort((minute, account))
    first = np.r_[True, np.diff(account[order]) != 0]
    return np.sort(owner[order][first] * SPAN + minute[order][first])


class Events:
    """Payments between different owners, sorted by owner and then by minute."""

    def __init__(self, owner: np.ndarray, pay: Payments, rows: np.ndarray, new: np.ndarray) -> None:
        key = owner[rows] * SPAN + pay.minute[rows]
        order = np.argsort(key, kind="stable")
        self.key, kept = key[order], rows[order]
        ach = pay.kind[kept] == FORMATS.index("ACH")
        self.totals = {
            name: np.r_[0.0, np.cumsum(values, dtype=np.float64)]
            for name, values in (("ach", ach), ("usd", pay.usd[kept]), ("new", new[kept]))
        }

    def history(self, owner: np.ndarray, minute: np.ndarray, way: str) -> dict[str, np.ndarray]:
        base = owner * SPAN
        end = np.searchsorted(self.key, base + minute)
        start = np.searchsorted(self.key, base)
        day = np.searchsorted(self.key, base + np.maximum(minute - DAY, 0))
        last = self.key[np.maximum(end - 1, 0)] - base
        result = {
            f"{way}_all": end - start,
            f"{way}_24h": end - day,
            f"{way}_ach_24h": self.totals["ach"][end] - self.totals["ach"][day],
            f"{way}_owners": self.totals["new"][end] - self.totals["new"][start],
            f"hours_since_{way}": np.where(end > start, (minute - last) / 60, np.nan),
        }
        if way == "out":
            spent = self.totals["usd"][end] - self.totals["usd"][day]
            result["out_usd_24h"] = np.log1p(np.maximum(spent, 0))
        return result


def build(transactions: Path, accounts: Path, output: Path) -> None:
    """Write one row per payment, in transaction ID order. Labels are never read here."""
    pay = read_payments(transactions)
    codes = owner_codes(accounts)
    owners = {"so": codes[pay.sender], "ro": codes[pay.receiver]}
    apart = np.flatnonzero(owners["so"] != owners["ro"])
    pair = owners["so"] * (codes.max() + 1) + owners["ro"]
    if codes.max() > 1 << 20:
        pair = np.unique(pair, return_inverse=True)[1].astype(np.int64)
    order = np.lexsort((pay.ids, pair))
    new = np.zeros(len(pair), bool)
    new[order] = np.r_[True, np.diff(pair[order]) != 0]
    events = {
        "out": Events(owners["so"], pay, apart, new),
        "in": Events(owners["ro"], pay, apart, new),
    }
    both = np.concatenate
    uses = {
        "accounts": first_uses(
            both([owners["so"], owners["ro"]]), both([pay.sender, pay.receiver]),
            both([pay.minute, pay.minute]),
        ),
        "paying": first_uses(owners["so"], pay.sender, pay.minute),
        "paid": first_uses(owners["ro"], pay.receiver, pay.minute),
    }  # fmt: skip
    columns: dict[str, np.ndarray] = {}
    for side, owner in owners.items():
        for name, key in uses.items():
            count = np.searchsorted(key, owner * SPAN + pay.minute)
            count -= np.searchsorted(key, owner * SPAN)
            columns[f"{side}_{name}"] = count.astype(np.float32)
        for way, side_events in events.items():
            for name, values in side_events.history(owner, pay.minute, way).items():
                columns[f"{side}_{name}"] = values.astype(np.float32)
    key = np.sort(pair * SPAN + pay.minute)
    end = np.searchsorted(key, pair * SPAN + pay.minute)
    before = end - np.searchsorted(key, pair * SPAN)
    gap = pay.minute - (key[np.maximum(end - 1, 0)] - pair * SPAN)
    columns["owners_before"] = before.astype(np.float32)
    columns["owners_hours_since"] = np.where(before > 0, gap / 60, np.nan).astype(np.float32)
    output.parent.mkdir(parents=True, exist_ok=True)
    table = {"transaction_id": pay.ids} | {name: columns[name] for name in NAMES}
    pq.write_table(pa.table(table), output, compression="zstd")


def explain(name: str, value: float) -> str | None:
    """Say what a value means to an analyst."""
    if name.endswith("usd_24h"):
        value = float(np.expm1(value))
    if name == "owners_before" and value == 0:
        return "First payment from this owner to the other"
    return REASONS[name].format(v=value).replace(" 1 times", " 1 time")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("data/processed"))
    folder = parser.parse_args().folder
    build(folder / "transactions.parquet", folder / "accounts.parquet", folder / "owners.parquet")


if __name__ == "__main__":
    main()
