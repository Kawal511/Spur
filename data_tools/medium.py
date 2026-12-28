"""Prepare days 1 to 10 of HI-Medium as a fresh test for the risk model.

It goes to data/medium and never into the database. The models are not trained on it, and it is
used only once every choice has been made on HI-Small (D-033).
"""

from dataclasses import replace
from datetime import datetime
from pathlib import Path

import duckdb

from data_tools.load import Dataset, build_tables, match_schemes, write_parquet

FOLDER = Path("data/medium")
FIRST_DAY_LEFT_OUT = b"2022/09/11"


def keep_early_days(source: Path, target: Path) -> None:
    """Dates are written year first, so comparing the text is the same as comparing the dates."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as lines, target.open("wb") as output:
        output.write(next(lines))
        output.writelines(line for line in lines if line < FIRST_DAY_LEFT_OUT)


def main() -> None:
    raw = Path("data/raw")
    data = Dataset(
        raw / "HI-Medium_Trans.csv", raw / "HI-Medium_accounts.csv", raw / "HI-Medium_Patterns.txt",
        datetime(2022, 9, 11),
    )  # fmt: skip
    early = Path("data/tmp/HI-Medium_early.csv")
    keep_early_days(data.transactions, early)
    with duckdb.connect() as duck:
        duck.execute("SET memory_limit = '5GB'; SET temp_directory = 'data/tmp'; SET threads = 6")
        build_tables(duck, replace(data, transactions=early))
        match_schemes(duck, data)
        write_parquet(duck, FOLDER)
        found = duck.execute(
            """SELECT count(*), count(l.transaction_id), min(occurred_at), max(occurred_at),
                   count(*) FILTER (from_account_id IS NULL OR to_account_id IS NULL)
               FROM core.transactions LEFT JOIN ground_truth.laundering_transactions l
                   USING (transaction_id)"""
        ).fetchone()
    early.unlink()
    print("Payments, laundering, first, last, unknown accounts:", *found)


if __name__ == "__main__":
    main()
