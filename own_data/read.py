"""Read payments from files or a database, check them, and shape them into Spur's tables."""

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import psycopg

from data_tools.load import TABLES, count
from ml.features import FORMATS
from own_data.settings import DataError, Settings, Source
from spur.settings import Settings as Secrets

MAX_MINUTES = 1 << 21
LONGEST_NOTE = 500
LONGEST_TEXT = 120
SIZES = ("micro", "small", "medium", "large")
OWN_TABLES = {"core.currencies": "name, units_per_usd"} | TABLES | {
    "core.entity_profiles": "entity_id, display_name, principal_name, principal_birth_year, "
    "sector, turnover_band, segment, customer_since",
    "core.payment_notes": "transaction_id, note",
    "core.watchlist": "watchlist_id, full_name, birth_year, reason",
}  # fmt: skip


@dataclass
class Summary:
    lines: list[tuple[str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sources: list[tuple[str, str, int]] = field(default_factory=list)


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def text(column: str, longest: int = LONGEST_TEXT) -> str:
    """One clean line. Control and invisible characters go, so nothing can hide in a name."""
    line = rf"regexp_replace({column}, '[\p{{Cc}}\p{{Cf}}\s]+', ' ', 'g')"
    return f"nullif(left(trim({line}), {longest}), '')"


@contextmanager
def as_file(source: Source, folder: Path) -> Iterator[Path]:
    """Copy the result of a query to a temporary file. The session cannot change your database."""
    if source.file:
        yield source.file
        return
    url = Secrets().source_url
    if url is None or not url.get_secret_value():
        raise DataError("To use a query, put the address of your database in SPUR_SOURCE_URL")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / "query.csv"
    try:
        with (
            psycopg.connect(
                url.get_secret_value(), options="-c default_transaction_read_only=on"
            ) as conn,
            target.open("wb") as file,
            conn.cursor().copy(f"COPY ({source.query}) TO STDOUT (FORMAT csv, HEADER)") as rows,  # type: ignore[arg-type]
        ):
            for block in rows:
                file.write(block)
        yield target
    except psycopg.Error as error:
        raise DataError(f"Your database refused the query: {str(error).splitlines()[0]}") from None
    finally:
        target.unlink(missing_ok=True)


def read_source(
    duck: duckdb.DuckDBPyConnection, source: Source, table: str, settings: Settings, done: Summary
) -> None:
    """Copy the chosen columns as text, under our own names."""
    with as_file(source, settings.folder / "tmp") as path:
        if path.suffix.lower() == ".parquet":
            reader = "read_parquet(?)"
        else:
            reader = "read_csv(?, header = true, all_varchar = true)"
        place = [path.as_posix()]
        try:
            found = [
                row[0] for row in duck.execute(f"DESCRIBE SELECT * FROM {reader}", place).fetchall()
            ]
            wanted = source.columns()
            missing = sorted(set(wanted.values()) - set(found))
            if missing:
                raise DataError(
                    f"The {table} have no column named {', '.join(missing)}. "
                    f"Found: {', '.join(found)}"
                )
            columns = ", ".join(
                f"trim({quoted(theirs)}::VARCHAR) AS {ours}" for ours, theirs in wanted.items()
            )
            duck.execute(
                f"""CREATE TEMP TABLE raw_{table} AS
                    SELECT row_number() OVER () AS source_row, {columns} FROM {reader}""",
                place,
            )
        except duckdb.Error as error:
            raise DataError(f"The {table} cannot be read: {str(error).splitlines()[0]}") from None
        with path.open("rb") as file:
            digest = hashlib.file_digest(file, "sha256").hexdigest()
    for ours in type(source).model_fields:
        if ours not in wanted and ours not in ("file", "query"):
            duck.execute(f"ALTER TABLE raw_{table} ADD COLUMN {ours} VARCHAR")
    done.sources.append((f"{settings.name}: {table}", digest, count(duck, f"raw_{table}")))


def number(column: str, decimal_comma: bool) -> str:
    """Read an amount only if its separators are clear, so 1,5 never becomes 15."""
    thousands, point = (r"\.", ",") if decimal_comma else (",", r"\.")
    shape = rf"^(\d{{1,3}}({thousands}\d{{3}})+|\d+)({point}\d+)?$"
    drop, mark = (".", ",") if decimal_comma else (",", ".")
    plain = f"replace(replace({column}, '{drop}', ''), '{mark}', '.')"
    return (
        f"CASE WHEN regexp_matches({column}, '{shape}') "
        f"THEN try_cast({plain} AS DECIMAL(24, 6)) END"
    )


def clean_payments(duck: duckdb.DuckDBPyConnection, settings: Settings, done: Summary) -> None:
    """Turn text into times, amounts and currencies, and stop at rows that cannot be read."""
    reading = settings.reading
    values: list[str] = [reading.default_currency] * 2
    when = "try_cast(time AS TIMESTAMP)"
    if reading.time_format:
        when = "try_strptime(time, ?)"
        values.insert(0, reading.time_format)
    paid = number("amount", reading.decimal_comma)
    received = number("amount_received", reading.decimal_comma)
    values += [",".join(value.lower() for value in reading.laundering_values)]
    duck.execute("CREATE TEMP TABLE types (theirs VARCHAR, ours VARCHAR)")
    if settings.payment_types:
        duck.executemany("INSERT INTO types VALUES (?, ?)", list(settings.payment_types.items()))
    duck.execute(
        f"""CREATE TEMP TABLE clean AS SELECT source_row,
                {when} AS occurred_at,
                coalesce({text("from_bank")}, '') AS from_bank,
                {text("from_account")} AS from_number,
                coalesce({text("to_bank")}, '') AS to_bank, {text("to_account")} AS to_number,
                {paid} AS amount_paid,
                CASE WHEN amount_received IS NULL THEN {paid} ELSE {received} END
                    AS amount_received,
                coalesce(nullif(p.currency, ''), ?) AS paid_currency,
                coalesce(nullif(currency_received, ''), nullif(p.currency, ''), ?)
                    AS received_currency,
                coalesce(types.ours, {text("type", 40)}, 'Unknown') AS payment_format,
                {text("note", LONGEST_NOTE)} AS note,
                coalesce(lower(label) IN (SELECT unnest(string_split(?, ','))), false)
                    AS laundering
            FROM raw_payments p LEFT JOIN types ON types.theirs = p.type""",
        values,
    )
    rates = {"USD": 1.0, "US Dollar": 1.0} | settings.units_per_usd
    used = {
        row[0]
        for row in duck.execute(
            "SELECT paid_currency FROM clean UNION SELECT received_currency FROM clean"
        ).fetchall()
    }
    if unknown := sorted(used - set(rates)):
        raise DataError(
            "Add how many units make one US dollar, under [units_per_usd], for: "
            + ", ".join(unknown[:20])
        )
    duck.execute("CREATE TABLE core.currencies (name VARCHAR, units_per_usd DOUBLE)")
    duck.executemany("INSERT INTO core.currencies VALUES (?, ?)", [(n, rates[n]) for n in used])
    bad = {
        "a time that cannot be read": "occurred_at IS NULL",
        "no sending or receiving account": "from_number IS NULL OR to_number IS NULL",
        "an amount that cannot be read or is not above zero": "NOT coalesce(amount_paid > 0 "
        "AND amount_received > 0, false)",
    }
    problems = [
        f"{total:,} payments have {name}"
        for name, rule in bad.items()
        if (total := count(duck, f"clean WHERE {rule}"))
    ]
    if problems and not reading.skip_bad_rows:
        raise DataError(
            "Nothing was loaded. " + "; ".join(problems)
            + ". Fix them, change [reading], or set skip_bad_rows = true"
        )  # fmt: skip
    for rule in bad.values():
        duck.execute(f"DELETE FROM clean WHERE {rule}")
    done.warnings += [f"Left out: {problem}" for problem in problems]


def build_accounts(duck: duckdb.DuckDBPyConnection, settings: Settings, done: Summary) -> None:
    """One account per bank and number. Details come from the accounts file, where there is one."""
    banks_known = settings.payments.from_bank is not None and settings.payments.to_bank is not None
    has_bank = settings.accounts is not None and settings.accounts.bank is not None
    by_bank = banks_known and has_bank
    if settings.accounts is None:
        columns = ", ".join(f"NULL::VARCHAR AS {name}" for name in ACCOUNT_FIELDS)
        duck.execute(f"CREATE TEMP TABLE raw_accounts AS SELECT {columns} WHERE false")
    key = "account, bank" if by_bank else "account"
    if repeated := count(
        duck, f"(SELECT {key} FROM raw_accounts GROUP BY {key} HAVING count(*) > 1)"
    ):
        raise DataError(f"Nothing was loaded. {repeated:,} accounts are listed more than once")
    details = ", ".join(
        f"{text('r.' + name)} AS {name}"
        for name in ACCOUNT_FIELDS
        if name not in ("account", "bank")
    )
    same_bank = f"AND coalesce({text('r.bank')}, '') = s.bank" if by_bank else ""
    duck.execute(
        f"""CREATE TEMP TABLE people AS
            WITH sides AS (
                SELECT from_bank AS bank, from_number AS number FROM clean
                UNION SELECT to_bank, to_number FROM clean)
            SELECT s.bank AS key, s.number,
                coalesce(nullif(s.bank, ''), {text("r.bank")}, 'Unknown bank') AS bank_name,
                r.account IS NOT NULL AS known, {details}
            FROM sides s LEFT JOIN raw_accounts r ON {text("r.account")} = s.number {same_bank}"""
    )
    duck.execute(
        """ALTER TABLE people ADD COLUMN entity_id VARCHAR;
           UPDATE people SET entity_id =
               coalesce('O-' || owner, 'N-' || bank_name || '-' || number);
           CREATE TABLE core.banks AS SELECT
               (row_number() OVER (ORDER BY name))::INTEGER AS bank_id, name
               FROM (SELECT DISTINCT bank_name AS name FROM people);
           CREATE TABLE core.accounts AS SELECT
               (row_number() OVER (ORDER BY bank_id, number, key))::INTEGER AS account_id,
               bank_id, number AS account_number, entity_id, key
           FROM people JOIN core.banks ON name = bank_name"""
    )
    if count(
        duck, "(SELECT 1 FROM core.accounts GROUP BY bank_id, account_number HAVING count(*) > 1)"
    ):
        raise DataError("Nothing was loaded. Give both from_bank and to_bank, or neither")
    if settings.accounts:
        missing = count(duck, "people WHERE NOT known")
        if missing:
            done.warnings.append(f"{missing:,} accounts are not in the accounts file")


def build_owners(duck: duckdb.DuckDBPyConnection, done: Summary) -> None:
    """Anything that was not given is stored as unknown, never guessed."""
    first = {name: f"min({name})" for name in ("owner_kind", "contact_name", "sector", "segment")}
    duck.execute(
        f"""CREATE TEMP TABLE owners AS SELECT entity_id,
                coalesce(min(owner_name), 'Account ' || min(number)) AS display_name,
                coalesce({first["owner_kind"]}, 'Unknown') AS kind,
                {first["contact_name"]} AS contact,
                try_cast(min(birth_year) AS SMALLINT) AS birth_year,
                coalesce({first["sector"]}, 'Unknown') AS sector,
                coalesce(lower(min(size)), 'unknown') AS size,
                coalesce({first["segment"]}, 'Unknown') AS segment,
                try_cast(min(customer_since) AS DATE) AS customer_since
            FROM people GROUP BY entity_id;
            CREATE TABLE core.entities AS
                SELECT entity_id, display_name AS source_name, kind FROM owners;
            CREATE TABLE core.entity_profiles AS SELECT entity_id, display_name,
                coalesce(contact, display_name) AS principal_name,
                CASE WHEN birth_year BETWEEN 1880 AND 2100 THEN birth_year END
                    AS principal_birth_year, sector,
                CASE WHEN size IN {SIZES} THEN size ELSE 'unknown' END AS turnover_band,
                segment, customer_since
            FROM owners"""
    )
    odd = count(duck, f"owners WHERE size NOT IN {(*SIZES, 'unknown')}")
    if odd:
        done.warnings.append(f"{odd:,} owners have a size other than {', '.join(SIZES)}")


def build_payments(duck: duckdb.DuckDBPyConnection) -> None:
    """Number the payments in time order, shuffled within a minute, so order reveals nothing."""
    duck.execute(
        """CREATE TEMP TABLE numbered AS SELECT row_number() OVER (
               ORDER BY date_trunc('minute', occurred_at), md5(source_row::VARCHAR), source_row)
               AS transaction_id, * FROM clean;
           CREATE TABLE core.transactions AS SELECT t.transaction_id, t.occurred_at,
               f.account_id AS from_account_id, d.account_id AS to_account_id, t.amount_paid,
               t.paid_currency, t.amount_received, t.received_currency, t.payment_format,
               true AS in_main_period
           FROM numbered t
           JOIN core.accounts f ON f.key = t.from_bank AND f.account_number = t.from_number
           JOIN core.accounts d ON d.key = t.to_bank AND d.account_number = t.to_number
           ORDER BY t.transaction_id;
           CREATE TABLE core.payment_notes AS
               SELECT transaction_id, note FROM numbered WHERE note IS NOT NULL;
           CREATE TABLE ground_truth.laundering_transactions AS
               SELECT transaction_id FROM numbered WHERE laundering;
           CREATE TABLE ground_truth.source_rows AS
               SELECT transaction_id, source_row FROM numbered;
           CREATE TABLE ground_truth.schemes (scheme_id INTEGER, pattern VARCHAR, detail VARCHAR,
               starts_at TIMESTAMP, ends_at TIMESTAMP);
           CREATE TABLE ground_truth.scheme_transactions (transaction_id BIGINT,
               scheme_id INTEGER)"""
    )
    if count(duck, "core.transactions") != count(duck, "clean"):
        raise DataError("Nothing was loaded. Some payments were lost while joining accounts")


def build_watchlist(duck: duckdb.DuckDBPyConnection, settings: Settings) -> None:
    source = "raw_watchlist"
    if settings.watchlist is None:
        source = "(SELECT 1 AS source_row, '' AS name, '' AS birth_year, '' AS reason WHERE false)"
    duck.execute(
        f"""CREATE TABLE core.watchlist AS SELECT source_row::INTEGER AS watchlist_id,
                {text("name")} AS full_name, try_cast(birth_year AS SMALLINT) AS birth_year,
                coalesce({text("reason")}, 'Listed') AS reason
            FROM {source} WHERE {text("name")} IS NOT NULL"""
    )


ACCOUNT_FIELDS = (
    "account", "bank", "owner", "owner_name", "owner_kind", "contact_name", "birth_year",
    "sector", "size", "segment", "customer_since",
)  # fmt: skip


def summarise(duck: duckdb.DuckDBPyConnection, done: Summary) -> None:
    payments, first, last, midnight = duck.execute(
        """SELECT count(*), min(occurred_at), max(occurred_at),
               count(*) FILTER (occurred_at = date_trunc('day', occurred_at)) FROM clean"""
    ).fetchone()
    if not payments:
        raise DataError("Nothing was loaded. There are no payments that can be read")
    if (last - first).total_seconds() / 60 >= MAX_MINUTES:
        raise DataError("Nothing was loaded. The data covers four years or more")
    types = [r[0] for r in duck.execute("SELECT DISTINCT payment_format FROM clean").fetchall()]
    laundering = count(duck, "ground_truth.laundering_transactions")
    done.lines += [
        ("Payments", f"{payments:,}"),
        ("Period", f"{first:%d %B %Y} to {last:%d %B %Y}"),
        ("Accounts", f"{count(duck, 'core.accounts'):,}"),
        ("Owners", f"{count(duck, 'core.entities'):,}"),
        ("Notes", f"{count(duck, 'core.payment_notes'):,}"),
        ("Watchlist", f"{count(duck, 'core.watchlist'):,}"),
        ("Known laundering", f"{laundering:,} payments"),
    ]
    own = sorted(set(types) - set(FORMATS))
    if own:
        done.warnings.append(
            f"Payment types that Spur does not know: {', '.join(own[:10])}. This works, but you "
            f"can match them to {', '.join(FORMATS)} under [payment_types]"
        )
    if midnight == payments:
        done.warnings.append(
            "The times have no hours. Spur never uses payments of the same minute as history, so "
            "alerts will be weaker"
        )


def build(duck: duckdb.DuckDBPyConnection, settings: Settings) -> Summary:
    """Make every table inside DuckDB. Nothing is written anywhere else yet."""
    done = Summary()
    duck.execute("ATTACH ':memory:' AS core")
    duck.execute("ATTACH ':memory:' AS ground_truth")
    read_source(duck, settings.payments, "payments", settings, done)
    if settings.accounts:
        read_source(duck, settings.accounts, "accounts", settings, done)
    if settings.watchlist:
        read_source(duck, settings.watchlist, "watchlist", settings, done)
    clean_payments(duck, settings, done)
    build_accounts(duck, settings, done)
    build_owners(duck, done)
    build_payments(duck)
    build_watchlist(duck, settings)
    summarise(duck, done)
    return done
