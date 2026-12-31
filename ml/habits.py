"""Ask whether a payment is normal for its accounts: same currency, same type, similar amounts.

Like ml.features, everything uses earlier minutes only. Kept separate because these questions
compare a payment with single earlier payments, which is quicker with sorted arrays than with SQL.
"""

import argparse
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from ml.features import FORMATS, rates_beside

SPAN = 1 << 21
CODES = 1024
RECENT = 30
TWO_DAYS = 2880
CHUNK = 40_000
SIMILAR, SAME = 0.1, 0.02
NOTHING_ALIKE = 9.0
REASONS = {
    "s_same_type": "Sender used this payment type {v:.0f} times before",
    "s_same_currency": "Sender paid in this currency {v:.0f} times before",
    "r_same_type": "Receiver was paid by this payment type {v:.0f} times before",
    "r_same_currency": "Receiver was paid in this currency {v:.0f} times before",
    "s_balance": "Sender has received about USD {v:,.0f} more than it paid out",
    "r_balance": "Receiver has received about USD {v:,.0f} more than it paid out",
    "s_part_of_balance": "Payment is {v:.0%} of the money the sender had kept",
    "r_part_of_balance": "Payment is {v:.0%} of the money the receiver had kept",
    "s_match_in": "A similar amount reached the sender in the previous 48 hours",
    "s_alike_in": "Sender received {v:.0f} similar amounts in the previous 48 hours",
    "s_repeats": "Sender made {v:.0f} payments of the same size in the previous 48 hours",
    "r_repeats": "Receiver got {v:.0f} payments of the same size in the previous 48 hours",
    "r_match_out": "Receiver had recently paid out a similar amount",
    "s_two_step_flow": "About USD {v:,.0f} came to the sender through accounts just paid by others",
    "s_relay_payers": "{v:.0f} accounts that paid the sender had just been paid themselves",
    "s_top_payer_share": "One account supplied {v:.0%} of the sender's recent money",
    "s_top_payee_share": "One account took {v:.0%} of the sender's recent payments",
}
NAMES = list(REASONS)


@dataclass(frozen=True)
class Payments:
    ids: np.ndarray
    minute: np.ndarray
    sender: np.ndarray
    receiver: np.ndarray
    usd: np.ndarray
    kind: np.ndarray
    currency: np.ndarray


class Side:
    """One direction of every account's payments, sorted by account and then by minute."""

    def __init__(self, pay: Payments, own: np.ndarray, other: np.ndarray) -> None:
        moved = np.flatnonzero(pay.sender != pay.receiver)
        key = own[moved] * SPAN + pay.minute[moved]
        order = np.argsort(key, kind="stable")
        rows = moved[order]
        self.key, self.other = key[order], other[rows]
        self.minute, self.usd = pay.minute[rows], pay.usd[rows]
        self.total = np.r_[0.0, np.cumsum(self.usd)]

    def before(self, account: np.ndarray, minute: np.ndarray) -> np.ndarray:
        """Position just after the account's last payment earlier than the minute."""
        return np.searchsorted(self.key, account * SPAN + np.maximum(minute, 0))

    def amount(self, account: np.ndarray, start: np.ndarray, end: np.ndarray) -> np.ndarray:
        return self.total[self.before(account, end)] - self.total[self.before(account, start)]

    def latest(self, account: np.ndarray, minute: np.ndarray) -> tuple[np.ndarray, ...]:
        """The latest payments of the previous 48 hours: other account, minute, amount, mask."""
        rows = self.before(account, minute)[:, None] - 1 - np.arange(RECENT)
        real = rows >= self.before(account, minute - TWO_DAYS)[:, None]
        rows = np.where(real, rows, 0)
        return self.other[rows], self.minute[rows], np.where(real, self.usd[rows], 0.0), real


def read_payments(transactions: Path) -> Payments:
    rates = rates_beside(transactions)
    with duckdb.connect() as duck:
        found = duck.execute(
            """WITH rates AS (SELECT unnest(?::VARCHAR[]) AS currency, unnest(?::DOUBLE[]) AS units)
               SELECT transaction_id AS id, epoch(occurred_at)::BIGINT // 60 AS minute,
                   from_account_id::BIGINT AS s, to_account_id::BIGINT AS r,
                   amount_paid::DOUBLE / units AS usd,
                   coalesce(list_position(?::VARCHAR[], payment_format),
                       100 + hash(payment_format) % 900)::BIGINT - 1 AS kind,
                   list_position(?::VARCHAR[], paid_currency)::BIGINT - 1 AS currency
               FROM read_parquet(?) JOIN rates ON currency = paid_currency ORDER BY id""",
            [list(rates), list(rates.values()), FORMATS, list(rates),
             transactions.as_posix()],
        ).fetchnumpy()  # fmt: skip
    values = {name: np.asarray(column) for name, column in found.items()}
    minute = values["minute"] - values["minute"].min()
    if minute.max() >= SPAN:
        raise ValueError("The data covers more than four years. Load a shorter period")
    return Payments(values["id"], minute, values["s"], values["r"], values["usd"],
                    values["kind"], values["currency"])  # fmt: skip


def times_before(account: np.ndarray, code: np.ndarray, minute: np.ndarray) -> np.ndarray:
    """How often the account did the same thing in earlier minutes."""
    group = (account * CODES + code) * SPAN
    known = np.sort(group + minute)
    return np.searchsorted(known, group + minute) - np.searchsorted(known, group)


def compare(pay: Payments, rows: slice, paid: Side, received: Side) -> dict[str, np.ndarray]:
    """Compare each payment with the latest ones around it."""
    s, r, now, usd = pay.sender[rows], pay.receiver[rows], pay.minute[rows], pay.usd[rows]
    size = np.log1p(usd)[:, None]
    out: dict[str, np.ndarray] = {}

    def gap(amounts: np.ndarray, real: np.ndarray) -> np.ndarray:
        return np.where(real, np.abs(np.log1p(amounts) - size), NOTHING_ALIKE)

    def top_share(amounts: np.ndarray) -> np.ndarray:
        return amounts.max(1) / np.maximum(amounts.sum(1), 1e-9)

    _, _, amounts, real = paid.latest(s, now)
    out["s_repeats"] = (gap(amounts, real) < SAME).sum(1)
    out["s_top_payee_share"] = top_share(amounts)
    payer, at, amounts, real = received.latest(s, now)
    out["s_match_in"] = gap(amounts, real).min(1)
    out["s_alike_in"] = (gap(amounts, real) < SIMILAR).sum(1)
    out["s_top_payer_share"] = top_share(amounts)
    reached = received.amount(payer.ravel(), at.ravel() - TWO_DAYS, at.ravel()).reshape(at.shape)
    out["s_two_step_flow"] = np.log1p(np.minimum(np.maximum(reached, 0), amounts).sum(1))
    out["s_relay_payers"] = ((reached > 0.005) & real).sum(1)
    _, _, amounts, real = received.latest(r, now)
    out["r_repeats"] = (gap(amounts, real) < SAME).sum(1)
    _, _, amounts, real = paid.latest(r, now)
    out["r_match_out"] = gap(amounts, real).min(1)
    return out


def build(transactions: Path, output: Path) -> None:
    """Write one row per payment, in transaction ID order. Labels are never read here."""
    pay = read_payments(transactions)
    count = len(pay.ids)
    paid = Side(pay, pay.sender, pay.receiver)
    received = Side(pay, pay.receiver, pay.sender)
    columns = {name: np.empty(count, np.float32) for name in NAMES}
    for side, account in (("s", pay.sender), ("r", pay.receiver)):
        columns[f"{side}_same_type"][:] = times_before(account, pay.kind, pay.minute)
        columns[f"{side}_same_currency"][:] = times_before(account, pay.currency, pay.minute)
        start = np.zeros(count, np.int64)
        kept = received.amount(account, start, pay.minute) - paid.amount(account, start, pay.minute)
        columns[f"{side}_balance"][:] = np.sign(kept) * np.log1p(np.abs(kept))
        columns[f"{side}_part_of_balance"][:] = pay.usd / np.where(kept > 0.005, kept, np.nan)
    for first in range(0, count, CHUNK):
        rows = slice(first, first + CHUNK)
        for name, values in compare(pay, rows, paid, received).items():
            columns[name][rows] = values
    output.parent.mkdir(parents=True, exist_ok=True)
    table = {"transaction_id": pay.ids, "minute": pay.minute} | columns
    pq.write_table(pa.table(table), output, compression="zstd")


def explain(name: str, value: float) -> str | None:
    """Say what a value means, or None if it would not help an analyst."""
    if name in ("s_match_in", "r_match_out") and value > SIMILAR:
        return None
    if name in ("s_balance", "r_balance", "s_two_step_flow"):
        value = float(np.expm1(value))
        if value < 1:
            return None
    if name.endswith(("_type", "_currency")) and value == 0:
        who = "sender" if name[0] == "s" else "receiver"
        return f"First time the {who} is seen with this {name.rsplit('_', 1)[1]}"
    return REASONS[name].format(v=value).replace(" 1 times", " 1 time")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("data/processed"))
    folder = parser.parse_args().folder
    build(folder / "transactions.parquet", folder / "habits.parquet")


if __name__ == "__main__":
    main()
