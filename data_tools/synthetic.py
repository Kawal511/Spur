"""Generate fictional profiles, payment notes and a watchlist.

Runs as spur_synth, a role that cannot read the laundering labels, so the output cannot depend on
them. All choices come from a hash of the seed and the record ID, so runs are repeatable.
"""

import random
import time
from datetime import datetime

import psycopg

from data_tools import vocabulary as words
from spur.db.connection import connect

SEED = "spur-1"
DECOYS = 240
PLANTED_PER_VARIATION = 10
TRAINING_END = datetime(2022, 9, 7)

PICK = """
CREATE FUNCTION pg_temp.pick(key text, purpose text, size integer) RETURNS integer
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT ((('x' || substr(md5('{seed}:' || purpose || ':' || key), 1, 15))::bit(60)::bigint)
        % size)::integer
$$
"""

PROFILES = """
INSERT INTO core.entity_profiles
WITH activity AS (
    SELECT e.entity_id, e.kind, count(t.transaction_id) AS payments
    FROM core.entities e
    LEFT JOIN core.accounts a USING (entity_id)
    LEFT JOIN core.transactions t
        ON t.from_account_id = a.account_id AND t.occurred_at < %(training_end)s
    GROUP BY e.entity_id, e.kind
), ranked AS (
    SELECT *, ntile(100) OVER (ORDER BY payments, entity_id) AS percentile FROM activity
), sized AS (
    SELECT *, CASE
        WHEN pg_temp.pick(entity_id, 'size-noise', 100) < 20
            THEN pg_temp.pick(entity_id, 'size', 100) + 1
        ELSE percentile END AS size
    FROM ranked
), named AS (
    SELECT *,
        (%(company_starts)s::text[])[1 + pg_temp.pick(entity_id, 'company', %(n_companies)s)]
            AS company,
        (%(sectors)s::text[])[1 + pg_temp.pick(entity_id, 'sector', %(n_sectors)s)] AS sector,
        (%(first)s::text[])[1 + pg_temp.pick(entity_id, 'first', %(n_first)s)] || ' '
            || (%(starts)s::text[])[1 + pg_temp.pick(entity_id, 'start', %(n_starts)s)]
            || (%(middles)s::text[])[1 + pg_temp.pick(entity_id, 'middle', %(n_middles)s)]
            || (%(ends)s::text[])[1 + pg_temp.pick(entity_id, 'end', %(n_ends)s)] AS principal
    FROM sized
)
SELECT entity_id,
    CASE kind
        WHEN 'Corporation' THEN company || ' ' || sector || ' Ltd'
        WHEN 'Partnership' THEN company || ' ' || sector || ' Partners'
        WHEN 'Sole Proprietorship' THEN company || ' ' || sector
        WHEN 'Individual' THEN principal
        ELSE company || ' ' || kind || ' Office' END,
    principal,
    1945 + pg_temp.pick(entity_id, 'birth', 55),
    CASE kind WHEN 'Individual' THEN 'Private individual'
              WHEN 'Country' THEN 'Public sector'
              WHEN 'Direct' THEN 'Financial services' ELSE sector END,
    CASE WHEN size <= 40 THEN 'micro' WHEN size <= 75 THEN 'small'
         WHEN size <= 95 THEN 'medium' ELSE 'large' END,
    CASE WHEN kind = 'Individual' THEN 'Personal' WHEN kind = 'Country' THEN 'Public'
         WHEN size <= 75 THEN 'Small business' WHEN size <= 95 THEN 'Commercial'
         ELSE 'Corporate' END,
    date '2022-08-01' - pg_temp.pick(entity_id, 'since', 5400)
FROM named
"""

NOTES = """
INSERT INTO core.payment_notes
SELECT transaction_id,
    replace((%(notes)s::text[])[1 + pg_temp.pick(transaction_id::text, 'note', %(n_notes)s)],
        '{n}', (10000 + pg_temp.pick(transaction_id::text, 'number', 90000))::text)
FROM core.transactions
WHERE payment_format <> 'Reinvestment'
    AND pg_temp.pick(transaction_id::text, 'has-note', 100) < 60
"""

SPELLINGS = [
    ("chenko", "tchenko"), ("kov", "koff"), ("zadeh", "zade"), ("vik", "wik"), ("quist", "kvist"),
    ("ghan", "gan"), ("sson", "son"), ("shvili", "schwili"), ("dze", "dse"), ("mann", "man"),
]  # fmt: skip


def transliterate(name: str) -> str:
    """Change the surname ending as another alphabet might, or fall back to doubling a vowel."""
    for old, new in SPELLINGS:
        if name.endswith(old):
            return name.removesuffix(old) + new
    first, surname = name.split(" ", 1)
    index = next(i for i, letter in enumerate(surname) if letter in "aeiou")
    return f"{first} {surname[: index + 1]}{surname[index:]}"


def mistype(name: str) -> str:
    """Swap two neighbouring, different letters inside the surname."""
    first, surname = name.split(" ", 1)
    index = next(i for i in range(1, len(surname) - 1) if surname[i] != surname[i + 1])
    swapped = surname[:index] + surname[index + 1] + surname[index] + surname[index + 2 :]
    return f"{first} {swapped}"


def reorder(name: str) -> str:
    first, surname = name.split(" ", 1)
    return f"{surname}, {first}"


def abbreviate(name: str) -> str:
    first, surname = name.split(" ", 1)
    return f"{first[0]}. {surname}"


VARIATIONS = {
    "exact": str,
    "transliteration": transliterate,
    "typing error": mistype,
    "reordered": reorder,
    "initial only": abbreviate,
}


def decoy_name(rng: random.Random) -> str:
    surname = (
        rng.choice(words.SURNAME_STARTS)
        + rng.choice(words.SURNAME_MIDDLES)
        + rng.choice(words.SURNAME_ENDS)
    )
    return f"{rng.choice(words.FIRST_NAMES)} {surname}"


def create_watchlist(conn: psycopg.Connection) -> None:
    """Mix planted variations of real customers' synthetic names with unrelated decoys.

    Decoys never share a full name and birth year with a customer.
    """
    rng = random.Random(SEED)  # noqa: S311
    needed = PLANTED_PER_VARIATION * len(VARIATIONS)
    customers = conn.execute(
        """SELECT entity_id, principal_name, principal_birth_year FROM core.entity_profiles
           ORDER BY pg_temp.pick(entity_id, 'watchlist', 1000000000), entity_id LIMIT %s""",
        (needed,),
    ).fetchall()
    taken = {
        tuple(row)
        for row in conn.execute(
            "SELECT principal_name, principal_birth_year FROM core.entity_profiles"
        )
    }
    entries: list[tuple[str, int, str | None, str | None]] = []
    kinds = list(VARIATIONS)
    for index, (entity_id, name, year) in enumerate(customers):
        kind = kinds[index % len(kinds)]
        entries.append((VARIATIONS[kind](name), year, entity_id, kind))
    while len(entries) < len(customers) + DECOYS:
        name, year = decoy_name(rng), rng.randint(1945, 1999)
        if (name, year) not in taken:
            entries.append((name, year, None, None))
    rng.shuffle(entries)
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO core.watchlist VALUES (%s, %s, %s, %s)",
            [
                (number, name, year, rng.choice(words.WATCHLIST_REASONS))
                for number, (name, year, _, _) in enumerate(entries, start=1)
            ],
        )
        cursor.executemany(
            "INSERT INTO ground_truth.watchlist_matches VALUES (%s, %s, %s)",
            [
                (number, entity_id, kind)
                for number, (_, _, entity_id, kind) in enumerate(entries, start=1)
                if entity_id
            ],
        )


def generate(db_name: str | None = None) -> None:
    """Replace all synthetic records in one transaction."""
    with connect("synth", db_name) as conn:
        conn.execute(PICK.replace("{seed}", SEED))
        conn.execute(
            """TRUNCATE core.entity_profiles, core.payment_notes, core.watchlist,
               ground_truth.watchlist_matches"""
        )
        lists = {
            "company_starts": (words.COMPANY_STARTS, "n_companies"),
            "sectors": (words.SECTORS, "n_sectors"),
            "first": (words.FIRST_NAMES, "n_first"),
            "starts": (words.SURNAME_STARTS, "n_starts"),
            "middles": (words.SURNAME_MIDDLES, "n_middles"),
            "ends": (words.SURNAME_ENDS, "n_ends"),
        }
        params: dict[str, object] = {"training_end": TRAINING_END}
        for key, (values, size_key) in lists.items():
            params |= {key: values, size_key: len(values)}
        conn.execute(PROFILES, params)
        conn.execute(NOTES, {"notes": words.NOTES, "n_notes": len(words.NOTES)})
        create_watchlist(conn)


def main() -> None:
    started = time.perf_counter()
    generate()
    print(f"Generated synthetic data ({time.perf_counter() - started:.0f} s)")


if __name__ == "__main__":
    main()
