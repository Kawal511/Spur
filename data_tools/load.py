"""Validate the AMLworld files and load them into PostgreSQL and Parquet.

Labels go only to the ground_truth schema and to data/restricted.
"""

import argparse
import hashlib
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import duckdb
import psycopg
from psycopg import sql

from data_tools.patterns import parse_patterns
from spur.currency import UNITS_PER_USD
from spur.db.connection import connect

RAW_COLUMNS = [
    "occurred_at", "from_bank", "from_number", "to_bank", "to_number", "amount_received",
    "received_currency", "amount_paid", "paid_currency", "payment_format", "is_laundering",
]  # fmt: skip
TRANSACTION_HEADER = (
    "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
    "Amount Paid,Payment Currency,Payment Format,Is Laundering"
)
ACCOUNT_HEADER = "Bank Name,Bank ID,Account Number,Entity ID,Entity Name"
TRANSACTION_COLUMNS = (
    "transaction_id, occurred_at, from_account_id, to_account_id, amount_paid, paid_currency, "
    "amount_received, received_currency, payment_format, in_main_period"
)
TABLES = {
    "core.banks": "bank_id, name",
    "core.entities": "entity_id, source_name, kind",
    "core.accounts": "account_id, bank_id, account_number, entity_id",
    "core.transactions": TRANSACTION_COLUMNS,
    "ground_truth.laundering_transactions": "transaction_id",
    "ground_truth.schemes": "scheme_id, pattern, detail, starts_at, ends_at",
    "ground_truth.scheme_transactions": "transaction_id, scheme_id",
}


class DataError(RuntimeError):
    """The source files do not match what the loader expects."""


@dataclass(frozen=True)
class Dataset:
    transactions: Path
    accounts: Path
    patterns: Path
    main_period_end: datetime

    @property
    def files(self) -> tuple[Path, Path, Path]:
        return self.transactions, self.accounts, self.patterns


def hi_small(raw_dir: Path = Path("data/raw")) -> Dataset:
    """The first moment outside the main period is 11 September 2022."""
    return Dataset(
        raw_dir / "HI-Small_Trans.csv",
        raw_dir / "HI-Small_accounts.csv",
        raw_dir / "HI-Small_Patterns.txt",
        datetime(2022, 9, 11),
    )


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def check_header(path: Path, expected: str) -> None:
    with path.open(encoding="utf-8") as handle:
        found = handle.readline().strip()
    if found != expected:
        raise DataError(f"{path.name}: unexpected columns: {found}")


def build_tables(duck: duckdb.DuckDBPyConnection, data: Dataset) -> None:
    """Clean the files inside DuckDB. Bank codes lose their leading zeros here.

    The order of rows in the source file reveals laundering, so transaction IDs are reissued in
    time order and shuffled within each minute. The original row numbers are restricted.
    """
    check_header(data.transactions, TRANSACTION_HEADER)
    check_header(data.accounts, ACCOUNT_HEADER)
    duck.execute("ATTACH ':memory:' AS core")
    duck.execute("ATTACH ':memory:' AS ground_truth")
    duck.execute(
        """CREATE TEMP TABLE raw_accounts AS SELECT "Bank Name" AS bank_name,
               "Bank ID"::INTEGER AS bank_id, "Account Number" AS account_number,
               "Entity ID" AS entity_id, "Entity Name" AS entity_name
           FROM read_csv(?, header = true, all_varchar = true)""",
        [str(data.accounts)],
    )
    duck.execute(
        """CREATE TEMP TABLE raw_transactions AS
           SELECT row_number() OVER (ORDER BY occurred_at, md5(source_row::VARCHAR), source_row)
               AS transaction_id, *
           FROM (SELECT row_number() OVER () AS source_row, * REPLACE (
                   strptime(occurred_at, '%Y/%m/%d %H:%M') AS occurred_at,
                   from_bank::INTEGER AS from_bank, to_bank::INTEGER AS to_bank)
               FROM read_csv(?, header = false, skip = 1, all_varchar = true, names = ?))""",
        [str(data.transactions), RAW_COLUMNS],
    )
    duck.execute(
        """CREATE TABLE core.banks AS SELECT DISTINCT bank_id, bank_name AS name FROM raw_accounts;
           CREATE TABLE core.entities AS SELECT DISTINCT entity_id, entity_name AS source_name,
               trim(split_part(entity_name, '#', 1)) AS kind FROM raw_accounts;
           CREATE TABLE core.accounts AS SELECT
               row_number() OVER (ORDER BY bank_id, account_number) AS account_id,
               bank_id, account_number, entity_id FROM raw_accounts;"""
    )
    duck.execute(
        """CREATE TABLE core.transactions AS SELECT t.transaction_id, t.occurred_at,
               f.account_id AS from_account_id, d.account_id AS to_account_id,
               t.amount_paid::DECIMAL(24, 6) AS amount_paid, t.paid_currency,
               t.amount_received::DECIMAL(24, 6) AS amount_received, t.received_currency,
               t.payment_format, t.occurred_at < ? AS in_main_period
           FROM raw_transactions t
           LEFT JOIN core.accounts f
               ON f.bank_id = t.from_bank AND f.account_number = t.from_number
           LEFT JOIN core.accounts d ON d.bank_id = t.to_bank AND d.account_number = t.to_number
           ORDER BY t.transaction_id""",
        [data.main_period_end],
    )
    duck.execute(
        """CREATE TABLE ground_truth.laundering_transactions AS
           SELECT transaction_id FROM raw_transactions WHERE is_laundering = '1';
           CREATE TABLE ground_truth.source_rows AS
           SELECT transaction_id, source_row FROM raw_transactions ORDER BY transaction_id"""
    )


def match_schemes(duck: duckdb.DuckDBPyConnection, data: Dataset) -> None:
    """Link each pattern row to its transaction by comparing every field."""
    schemes = parse_patterns(data.patterns.read_text(encoding="utf-8").splitlines())
    columns = ", ".join(f"{name} VARCHAR" for name in RAW_COLUMNS)
    duck.execute(f"CREATE TEMP TABLE pattern_rows (scheme_id INTEGER, {columns})")
    duck.executemany(
        f"INSERT INTO pattern_rows VALUES ({', '.join('?' * 12)})",  # noqa: S608
        [[scheme.scheme_id, *row] for scheme in schemes for row in scheme.rows],
    )
    duck.execute(
        "CREATE TEMP TABLE scheme_names (scheme_id INTEGER, pattern VARCHAR, detail VARCHAR)"
    )
    duck.executemany(
        "INSERT INTO scheme_names VALUES (?, ?, ?)",
        [[scheme.scheme_id, scheme.pattern, scheme.detail] for scheme in schemes],
    )
    duck.execute(
        """CREATE TABLE ground_truth.scheme_transactions AS
           SELECT t.transaction_id, p.scheme_id
           FROM pattern_rows p JOIN raw_transactions t
             ON t.is_laundering = '1' AND p.is_laundering = '1'
            AND t.occurred_at = strptime(p.occurred_at, '%Y/%m/%d %H:%M')
            AND t.from_bank = p.from_bank::INTEGER AND t.from_number = p.from_number
            AND t.to_bank = p.to_bank::INTEGER AND t.to_number = p.to_number
            AND t.amount_received = p.amount_received AND t.amount_paid = p.amount_paid
            AND t.received_currency = p.received_currency AND t.paid_currency = p.paid_currency
            AND t.payment_format = p.payment_format;
           CREATE TABLE ground_truth.schemes AS
           SELECT n.scheme_id, n.pattern, n.detail, min(t.occurred_at) AS starts_at,
                  max(t.occurred_at) AS ends_at
           FROM scheme_names n JOIN ground_truth.scheme_transactions s USING (scheme_id)
           JOIN core.transactions t USING (transaction_id) GROUP BY ALL"""
    )


def count(duck: duckdb.DuckDBPyConnection, query: str) -> int:
    return duck.execute(f"SELECT count(*) FROM {query}").fetchone()[0]  # noqa: S608


def validate(duck: duckdb.DuckDBPyConnection) -> None:
    """Stop before writing anything if the cleaned tables break a rule we rely on."""
    problems = {
        "transactions without a known account": count(
            duck, "core.transactions WHERE from_account_id IS NULL OR to_account_id IS NULL"
        ),
        "rows lost or repeated while joining": abs(
            count(duck, "core.transactions") - count(duck, "raw_transactions")
        ),
        "amounts that are not positive": count(
            duck, "core.transactions WHERE amount_paid <= 0 OR amount_received <= 0"
        ),
        "labels that are not 0 or 1": count(
            duck, "raw_transactions WHERE is_laundering NOT IN ('0', '1')"
        ),
        "repeated bank and account pairs": count(duck, "core.accounts")
        - count(duck, "(SELECT DISTINCT bank_id, account_number FROM core.accounts)"),
        "banks with two names": count(duck, "core.banks")
        - count(duck, "(SELECT DISTINCT bank_id FROM core.banks)"),
        "entities with two names": count(duck, "core.entities")
        - count(duck, "(SELECT DISTINCT entity_id FROM core.entities)"),
        "pattern rows not matched exactly once": abs(
            count(duck, "pattern_rows")
            - count(duck, "(SELECT DISTINCT transaction_id FROM ground_truth.scheme_transactions)")
        )
        + abs(count(duck, "pattern_rows") - count(duck, "ground_truth.scheme_transactions")),
    }
    found = [f"{total} {name}" for name, total in problems.items() if total]
    if found:
        raise DataError("Nothing was loaded. Found " + "; ".join(found))


def write_parquet(duck: duckdb.DuckDBPyConnection, output_dir: Path) -> None:
    """Keep the label file apart, so feature code cannot pick it up by accident."""
    for folder, table in (
        ("processed", "core.accounts"),
        ("processed", "core.transactions"),
        ("restricted", "ground_truth.laundering_transactions"),
        ("restricted", "ground_truth.scheme_transactions"),
        ("restricted", "ground_truth.schemes"),
        ("restricted", "ground_truth.source_rows"),
    ):
        target = output_dir / folder / f"{table.split('.')[1]}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        duck.execute(f"COPY {table} TO '{target.as_posix()}' (FORMAT parquet, COMPRESSION zstd)")


def drop_transaction_indexes(conn: psycopg.Connection) -> list[str]:
    """Remove slow-to-maintain indexes and foreign keys, and return the SQL that restores them."""
    table = "core.transactions"
    keys = conn.execute(
        """SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
           WHERE conrelid = %s::regclass AND contype = 'f'""",
        (table,),
    ).fetchall()
    indexes = conn.execute(
        """SELECT indexrelid::regclass::text, pg_get_indexdef(indexrelid) FROM pg_index
           WHERE indrelid = %s::regclass AND NOT indisprimary""",
        (table,),
    ).fetchall()
    for name, _ in keys:
        conn.execute(
            sql.SQL("ALTER TABLE core.transactions DROP CONSTRAINT {}").format(sql.Identifier(name))
        )
    for name, _ in indexes:
        conn.execute(f"DROP INDEX {name}")
    return [definition for _, definition in indexes] + [
        f'ALTER TABLE core.transactions ADD CONSTRAINT "{name}" {definition}'
        for name, definition in keys
    ]


def copy_table(
    duck: duckdb.DuckDBPyConnection,
    conn: psycopg.Connection,
    table: str,
    columns: str,
    folder: Path,
) -> None:
    export = folder / f"{table}.csv"
    duck.execute(
        f"COPY (SELECT {columns} FROM {table}) TO '{export.as_posix()}' (HEADER false)"  # noqa: S608
    )
    with (
        export.open("rb") as source,
        conn.cursor().copy(f"COPY {table} ({columns}) FROM STDIN (FORMAT csv)") as target,
    ):
        while block := source.read(1 << 20):
            target.write(block)
    export.unlink()


def store(
    duck: duckdb.DuckDBPyConnection, tables: dict[str, str], sources: list[tuple[str, str, int]],
    db_name: str | None, also_clear: tuple[str, ...] = (), synthetic: bool = True,
) -> None:  # fmt: skip
    """Replace the tables in one transaction, so a failure leaves the old data in place.

    Each source is a name, a hash of its content and its number of rows.
    """
    with tempfile.TemporaryDirectory() as folder, connect("owner", db_name) as conn:
        conn.execute(f"TRUNCATE {', '.join(['core.data_loads', *tables, *also_clear])} CASCADE")
        restore = drop_transaction_indexes(conn)
        for table, columns in tables.items():
            copy_table(duck, conn, table, columns, Path(folder))
        if "core.currencies" not in tables:
            for name, units in UNITS_PER_USD.items():
                conn.execute(
                    """INSERT INTO core.currencies VALUES (%s, %s)
                       ON CONFLICT (name) DO UPDATE SET units_per_usd = excluded.units_per_usd""",
                    (name, units),
                )
        for statement in restore:
            conn.execute(statement)
        for name, digest, total in sources:
            conn.execute(
                """INSERT INTO core.data_loads (file_name, sha256, row_count, synthetic)
                   VALUES (%s, %s, %s, %s)""",
                (name, digest, total, synthetic),
            )
    with connect("owner", db_name, autocommit=True) as conn:
        conn.execute("ANALYZE")


def already_loaded(hashes: dict[str, str], db_name: str | None) -> bool:
    with connect("owner", db_name) as conn:
        found = dict(conn.execute("SELECT file_name, sha256 FROM core.data_loads").fetchall())
    return found == hashes


def load(
    data: Dataset, output_dir: Path = Path("data"), db_name: str | None = None, force: bool = False
) -> bool:
    """Load a dataset. Returns False if the same files are already loaded."""
    missing = [str(path) for path in data.files if not path.exists()]
    if missing:
        raise DataError("Missing files: " + ", ".join(missing))
    hashes = {path.name: sha256(path) for path in data.files}
    if not force and already_loaded(hashes, db_name):
        return False
    with duckdb.connect() as duck:
        build_tables(duck, data)
        match_schemes(duck, data)
        validate(duck)
        write_parquet(duck, output_dir)
        rows = zip(data.files, ("raw_transactions", "raw_accounts", "pattern_rows"), strict=True)
        sources = [(path.name, hashes[path.name], count(duck, table)) for path, table in rows]
        store(duck, TABLES, sources, db_name)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="reload even if nothing changed")
    started = time.perf_counter()
    loaded = load(hi_small(), force=parser.parse_args().force)
    done = "Loaded HI-Small. Synthetic data was cleared; run data_tools.synthetic next"
    message = done if loaded else "HI-Small is already loaded; nothing changed"
    print(f"{message} ({time.perf_counter() - started:.0f} s)")


if __name__ == "__main__":
    main()
