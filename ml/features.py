"""Describe each transaction using only what happened in earlier minutes.

Time is kept in whole minutes, the precision of the source. Every history window ends one minute
before the transaction, so payments in the same minute are never used: their order is unknown.
"""

import json
import math
from dataclasses import dataclass
from pathlib import Path

import duckdb

from spur.currency import UNITS_PER_USD

FORMATS = ["ACH", "Bitcoin", "Cash", "Cheque", "Credit Card", "Reinvestment", "Wire"]


@dataclass(frozen=True)
class Feature:
    """A model input, the SQL that builds it, and a sentence that explains it to an analyst."""

    name: str
    sql: str
    reason: str
    payment_type: bool = False


def rates_beside(transactions: Path) -> dict[str, float]:
    """Own data brings its rates in currencies.json, in the same folder as the payments."""
    own = transactions.with_name("currencies.json")
    return json.loads(own.read_text(encoding="utf-8")) if own.exists() else UNITS_PER_USD


def account_features(side: str, person: str) -> list[Feature]:
    """The same history for either side: s is the sender's account and r is the receiver's."""
    p, day = person, "in the previous 24 hours"
    rows = [
        ("out_24h", "{h}.out_24h", f"{p} made {{v:.0f}} payments {day}"),
        ("in_24h", "{h}.in_24h", f"{p} received {{v:.0f}} payments {day}"),
        ("out_usd_24h", "{h}.out_cents_24h / 100", f"{p} paid out about USD {{v:,.0f}} {day}"),
        ("in_usd_24h", "{h}.in_cents_24h / 100", f"{p} received about USD {{v:,.0f}} {day}"),
        ("out_all", "{h}.out_all", f"{p} made {{v:.0f}} earlier payments in total"),
        ("in_all", "{h}.in_all", f"{p} received {{v:.0f}} earlier payments in total"),
        ("new_receivers_24h", "{h}.new_out_24h", f"{p} paid {{v:.0f}} new accounts {day}"),
        ("new_senders_24h", "{h}.new_in_24h", f"{p} was paid by {{v:.0f}} new accounts {day}"),
        ("receivers_all", "{h}.new_out_all", f"{p} has paid {{v:.0f}} different accounts"),
        ("senders_all", "{h}.new_in_all", f"{p} has been paid by {{v:.0f}} different accounts"),
        ("hours_since_out", "(t.minute - {h}.last_out) / 60.0",
         f"{p} last made a payment {{v:.1f}} hours earlier"),
        ("hours_since_in", "(t.minute - {h}.last_in) / 60.0",
         f"{p} last received money {{v:.1f}} hours earlier"),
        ("out_in_ratio_24h", "{h}.out_cents_24h / nullif({h}.in_cents_24h, 0)",
         f"{p} paid out {{v:.2f}} times what it received {day}"),
        ("own_24h", "{h}.own_24h",
         f"{p} moved money within its own account {{v:.0f}} times {day}"),
        ("payer_in_24h", "{u}.payer_in_24h",
         f"Accounts that paid the {p.lower()} had themselves received {{v:.0f}} payments"),
        ("payer_out_24h", "{u}.payer_out_24h",
         f"One account that paid the {p.lower()} had made {{v:.0f}} payments in 24 hours"),
        ("payee_in_24h", "{u}.payee_in_24h",
         f"One account paid by the {p.lower()} had received {{v:.0f}} payments in 24 hours"),
    ]  # fmt: skip
    ach = [
        ("ach_out_24h", "{h}.ach_out_24h", f"{p} made {{v:.0f}} ACH payments {day}"),
        ("ach_in_24h", "{h}.ach_in_24h", f"{p} received {{v:.0f}} ACH payments {day}"),
    ]
    return [
        Feature(f"{side}_{name}", sql.format(h=side, u=f"{side}2"), reason, group is ach)
        for group in (rows, ach)
        for name, sql, reason in group
    ]


FEATURES: list[Feature] = [
    Feature("amount_usd_log", "t.log_usd / 10000.0", "Payment of about USD {v:,.0f}"),
    Feature("amount_vs_usual", "t.log_usd / 10000.0 - s.avg_log_out / 10000.0",
            "Payment was {v:,.1f} times the sender's usual size"),
    Feature("cross_currency", "t.cross_currency", "The currency changed during the payment"),
    Feature("same_bank", "t.same_bank", "Both accounts are at the same bank"),
    Feature("same_owner", "t.same_owner", "Both accounts have the same owner"),
    Feature("self_transfer", "t.self_transfer", "Money moved within a single account"),
    Feature("hour", "(t.minute // 60) % 24", "Made between {v:02.0f}:00 and {v:02.0f}:59"),
    Feature("pair_before", "p.pair_before",
            "The sender had paid this receiver {v:.0f} times before"),
    Feature("hours_since_pair", "(t.minute - p.last_pair) / 60.0",
            "The sender last paid this receiver {v:.1f} hours earlier"),
    Feature("reverse_before", "coalesce(b.pair_total, 0)",
            "The receiver had paid the sender {v:.0f} times before"),
    *account_features("s", "Sender"),
    *account_features("r", "Receiver"),
    *[
        Feature(f"is_{name.lower().replace(' ', '_')}", f"t.payment_format = '{name}'",
                f"Paid by {name}", payment_type=True)
        for name in FORMATS
    ],
]  # fmt: skip
YES_OR_NO = {"cross_currency", "same_bank", "same_owner", "self_transfer"}
BY_NAME = {feature.name: feature for feature in FEATURES}
NAMES = [feature.name for feature in FEATURES]
NAMES_WITHOUT_PAYMENT_TYPE = [feature.name for feature in FEATURES if not feature.payment_type]


def explain(name: str, value: float) -> str | None:
    """Say what a feature value means, or None if it would not help an analyst.

    A missing yes-or-no fact, such as "not paid by cheque", is not a useful reason.
    """
    if (name in YES_OR_NO or name.startswith("is_")) and value == 0:
        return None
    if name in ("amount_usd_log", "amount_vs_usual"):
        value = math.exp(value) - (name == "amount_usd_log")
    if name == "pair_before" and value == 0:
        return "First payment from this sender to this receiver"
    return BY_NAME[name].reason.format(v=value).replace(" 1 times", " 1 time")


DAY = "RANGE BETWEEN 1440 PRECEDING AND 1 PRECEDING"
PAST = "RANGE BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING"

BASE = """
CREATE OR REPLACE TEMP TABLE tx AS
WITH rates AS (SELECT unnest(?::VARCHAR[]) AS currency, unnest(?::DOUBLE[]) AS units),
priced AS (
    SELECT t.*, t.amount_paid::DOUBLE / units AS usd
    FROM read_parquet(?) t JOIN rates ON currency = t.paid_currency
)
SELECT t.transaction_id AS id, epoch(t.occurred_at)::BIGINT // 60 AS minute,
    t.from_account_id AS s, t.to_account_id AS r, t.payment_format,
    round(usd * 100)::BIGINT AS cents, round(ln(usd + 1) * 10000)::BIGINT AS log_usd,
    t.paid_currency <> t.received_currency AS cross_currency,
    f.bank_id = d.bank_id AS same_bank, f.entity_id = d.entity_id AS same_owner,
    s = r AS self_transfer
FROM priced t
JOIN read_parquet(?) f ON f.account_id = t.from_account_id
JOIN read_parquet(?) d ON d.account_id = t.to_account_id
"""

PAIRS = f"""
CREATE OR REPLACE TEMP TABLE pair AS
SELECT id, row_number() OVER (PARTITION BY s, r ORDER BY minute, id) = 1 AS first_pair,
    count(*) OVER w AS pair_before, max(minute) OVER w AS last_pair
FROM tx WHERE NOT self_transfer
WINDOW w AS (PARTITION BY s, r ORDER BY minute {PAST});
CREATE OR REPLACE TEMP TABLE pair_minutes AS
SELECT s, r, minute, sum(count(*)) OVER (PARTITION BY s, r ORDER BY minute) AS pair_total
FROM tx WHERE NOT self_transfer GROUP BY s, r, minute;
"""

SIDES = """
    SELECT s AS account, minute, 1 AS o, 0 AS i, cents AS oc, 0 AS ic, log_usd AS lo,
        first_pair::INT AS no, 0 AS ni, (payment_format = 'ACH')::INT AS ao, 0 AS ai,
        0 AS own
    FROM tx JOIN pair USING (id)
    UNION ALL
    SELECT r, minute, 0, 1, 0, cents, 0, 0, first_pair::INT, 0, (payment_format = 'ACH')::INT,
        0
    FROM tx JOIN pair USING (id)
    UNION ALL
    SELECT s, minute, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1 FROM tx WHERE self_transfer
"""

HISTORY = f"""
CREATE OR REPLACE TEMP TABLE history AS
WITH minutes AS (
    SELECT account, minute, sum(o) AS o, sum(i) AS i, sum(oc) AS oc, sum(ic) AS ic,
        sum(lo) AS lo, sum(no) AS no, sum(ni) AS ni, sum(ao) AS ao, sum(ai) AS ai,
        sum(own) AS own
    FROM ({SIDES}) GROUP BY account, minute
)
SELECT account, minute,
    coalesce(sum(o) OVER d, 0) AS out_24h, coalesce(sum(i) OVER d, 0) AS in_24h,
    coalesce(sum(oc) OVER d, 0) AS out_cents_24h, coalesce(sum(ic) OVER d, 0) AS in_cents_24h,
    coalesce(sum(no) OVER d, 0) AS new_out_24h, coalesce(sum(ni) OVER d, 0) AS new_in_24h,
    coalesce(sum(ao) OVER d, 0) AS ach_out_24h, coalesce(sum(ai) OVER d, 0) AS ach_in_24h,
    coalesce(sum(own) OVER d, 0) AS own_24h,
    coalesce(sum(o) OVER p, 0) AS out_all, coalesce(sum(i) OVER p, 0) AS in_all,
    coalesce(sum(no) OVER p, 0) AS new_out_all, coalesce(sum(ni) OVER p, 0) AS new_in_all,
    sum(lo) OVER p / nullif(sum(o) OVER p, 0) AS avg_log_out,
    max(CASE WHEN o > 0 THEN minute END) OVER p AS last_out,
    max(CASE WHEN i > 0 THEN minute END) OVER p AS last_in
FROM minutes
WINDOW d AS (PARTITION BY account ORDER BY minute {DAY}),
       p AS (PARTITION BY account ORDER BY minute {PAST})
"""

NEIGHBOURS = f"""
CREATE OR REPLACE TEMP TABLE neighbours AS
WITH seen AS (
    SELECT tx.r AS account, tx.minute, h.in_24h AS payer_in, h.out_24h AS payer_out, 0 AS payee_in
    FROM tx JOIN history h ON h.account = tx.s AND h.minute = tx.minute
    WHERE NOT self_transfer
    UNION ALL
    SELECT tx.s, tx.minute, 0, 0, h.in_24h
    FROM tx JOIN history h ON h.account = tx.r AND h.minute = tx.minute
    WHERE NOT self_transfer
), minutes AS (
    SELECT account, minute, sum(payer_in) AS payer_in, max(payer_out) AS payer_out,
        max(payee_in) AS payee_in
    FROM (SELECT * FROM seen UNION ALL SELECT s, minute, 0, 0, 0 FROM tx WHERE self_transfer)
    GROUP BY account, minute
)
SELECT account, minute, coalesce(sum(payer_in) OVER d, 0) AS payer_in_24h,
    coalesce(max(payer_out) OVER d, 0) AS payer_out_24h,
    coalesce(max(payee_in) OVER d, 0) AS payee_in_24h
FROM minutes WINDOW d AS (PARTITION BY account ORDER BY minute {DAY})
"""


def build(transactions: Path, accounts: Path, output: Path, work_dir: Path | None = None) -> None:
    """Write one row per transaction with every feature. Labels are never read here.

    The neighbour columns look one step further: who paid the accounts that paid this one.
    """
    output.parent.mkdir(parents=True, exist_ok=True)
    columns = ", ".join(f"({f.sql})::FLOAT AS {f.name}" for f in FEATURES)
    rates = rates_beside(transactions)
    with duckdb.connect() as duck:
        duck.execute("SET memory_limit = '7GB'")
        if work_dir:
            work_dir.mkdir(parents=True, exist_ok=True)
            duck.execute(f"SET temp_directory = '{work_dir.as_posix()}'")
        account_file = accounts.as_posix()
        duck.execute(
            BASE,
            [list(rates), list(rates.values()), transactions.as_posix()] + [account_file] * 2,
        )
        for statement in (PAIRS, HISTORY, NEIGHBOURS):
            duck.execute(statement)
        duck.execute(
            f"""COPY (
                SELECT t.id AS transaction_id, t.minute, {columns}
                FROM tx t
                JOIN history s ON s.account = t.s AND s.minute = t.minute
                JOIN history r ON r.account = t.r AND r.minute = t.minute
                JOIN neighbours s2 ON s2.account = t.s AND s2.minute = t.minute
                JOIN neighbours r2 ON r2.account = t.r AND r2.minute = t.minute
                LEFT JOIN pair p ON p.id = t.id
                ASOF LEFT JOIN pair_minutes b
                    ON b.s = t.r AND b.r = t.s AND t.minute > b.minute
                ORDER BY t.id
            ) TO '{output.as_posix()}' (FORMAT parquet, COMPRESSION zstd)"""  # noqa: S608
        )


def main() -> None:
    folder = Path("data/processed")
    build(
        folder / "transactions.parquet",
        folder / "accounts.parquet",
        folder / "features.parquet",
        Path("data/tmp"),
    )


if __name__ == "__main__":
    main()
