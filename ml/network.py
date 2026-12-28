"""Tried and not used: describe the payment network as it looked at the end of each day.

Alone these features helped XGBoost, but they added nothing beside the graph network, so no model
reads them. Kept so the result in docs/experiments.md can be repeated. Needs the experiments group.

The ideas come from ExSTraQt (Tariq and others, arXiv 2604.02899): money flow over several hops,
communities, pass-through money and cycles. The code is our own. Unlike the original, each snapshot
holds only payments made before its closing time, so nobody can look into the future by accident.
"""

import argparse
import random
import time
from pathlib import Path

import duckdb
import igraph
import numpy as np

from ml.features import FORMATS, UNITS_PER_USD

FIRST_MINUTE = 27_699_840
MINUTES_PER_DAY = 1440
HOPS = 3
TOP = 20
FOLDER = Path("data/processed/network")


def load_payments(duck: duckdb.DuckDBPyConnection, transactions: Path, accounts: Path) -> None:
    """Payments in US dollars, with short codes for payment type and currency."""
    formats = " ".join(f"WHEN '{name}' THEN {i}" for i, name in enumerate(FORMATS))
    duck.execute(
        f"""CREATE TABLE pay AS
            WITH rates AS (
                SELECT unnest(?::VARCHAR[]) AS currency, unnest(?::DOUBLE[]) AS units)
            SELECT t.transaction_id AS id, epoch(t.occurred_at)::BIGINT // 60 AS minute,
                t.from_account_id::INTEGER AS s, t.to_account_id::INTEGER AS r,
                (t.amount_paid::DOUBLE / units)::FLOAT AS usd,
                CASE t.payment_format {formats} ELSE -1 END::TINYINT AS kind,
                f.bank_id AS s_bank, d.bank_id AS r_bank
            FROM read_parquet(?) t
            JOIN rates ON rates.currency = t.paid_currency
            JOIN read_parquet(?) f ON f.account_id = t.from_account_id
            JOIN read_parquet(?) d ON d.account_id = t.to_account_id
            ORDER BY minute""",  # noqa: S608
        [list(UNITS_PER_USD), list(UNITS_PER_USD.values()), transactions.as_posix(),
         accounts.as_posix(), accounts.as_posix()],
    )  # fmt: skip


def one_step(duck: duckdb.DuckDBPyConnection, close: int) -> None:
    """Totals for each account's incoming and outgoing side."""
    ach = FORMATS.index("ACH")
    duck.execute(
        f"""CREATE OR REPLACE TEMP TABLE edge AS
            SELECT s, r, sum(usd)::DOUBLE AS usd, count(*)::INTEGER AS n,
                min(minute) AS first, max(minute) AS last, any_value(s_bank) AS s_bank,
                any_value(r_bank) AS r_bank, count(*) FILTER (kind = {ach})::INTEGER AS ach
            FROM pay WHERE minute < {close} AND s <> r GROUP BY s, r"""  # noqa: S608
    )
    for side, own, other in (("o", "s", "r"), ("i", "r", "s")):
        duck.execute(
            f"""CREATE OR REPLACE TEMP TABLE side_{side} AS
                SELECT {own} AS a, count(*) AS {side}_people, sum(n) AS {side}_n,
                    sum(usd) AS {side}_usd, max(usd) AS {side}_max,
                    coalesce(stddev_pop(usd), 0) AS {side}_std,
                    count(DISTINCT {other}_bank) AS {side}_banks,
                    sum(ach) / sum(n) AS {side}_ach,
                    ({close} - min(first)) / 60.0 AS {side}_oldest,
                    ({close} - max(last)) / 60.0 AS {side}_newest,
                    max(n) AS {side}_repeat
                FROM edge GROUP BY {own}"""  # noqa: S608
        )


def flows(duck: duckdb.DuckDBPyConnection) -> None:
    """Follow the largest amounts forwards (f) and backwards (b) for several hops.

    The amount that survives a path is its smallest payment. Hubs are limited to their TOP partners.
    """
    for name, own, other in (("f", "s", "r"), ("b", "r", "s")):
        duck.execute(
            f"""CREATE OR REPLACE TEMP TABLE step AS SELECT {own} AS a, {other} AS b, usd
                FROM edge
                QUALIFY row_number() OVER (PARTITION BY {own} ORDER BY usd DESC, {other}) <= {TOP};
                CREATE OR REPLACE TEMP TABLE reach AS SELECT * FROM step"""  # noqa: S608
        )
        for hop in range(2, HOPS + 1):
            duck.execute(
                f"""CREATE OR REPLACE TEMP TABLE reach AS
                    SELECT x.a, y.b, sum(least(x.usd, y.usd)) AS usd
                    FROM reach x JOIN step y ON y.a = x.b WHERE x.a <> y.b GROUP BY x.a, y.b
                    QUALIFY row_number() OVER (
                        PARTITION BY x.a ORDER BY sum(least(x.usd, y.usd)) DESC, y.b) <= {TOP};
                    CREATE OR REPLACE TEMP TABLE flow_{name}{hop} AS
                    SELECT a, sum(usd) AS {name}{hop}_usd, count(*) AS {name}{hop}_people,
                        max(usd) AS {name}{hop}_max FROM reach GROUP BY a"""  # noqa: S608
            )


def pass_through(duck: duckdb.DuckDBPyConnection) -> None:
    """Money that arrives and later leaves, seen from the middle, the start and the end."""
    duck.execute(
        f"""CREATE OR REPLACE TEMP TABLE relay AS
            WITH arrive AS (SELECT * FROM edge
                    QUALIFY row_number() OVER (PARTITION BY r ORDER BY usd DESC, s) <= {TOP}),
                leave AS (SELECT * FROM edge
                    QUALIFY row_number() OVER (PARTITION BY s ORDER BY usd DESC, r) <= {TOP})
            SELECT x.s AS start, x.r AS middle, y.r AS finish, least(x.usd, y.usd) AS usd,
                least(x.usd, y.usd) / greatest(x.usd, y.usd) AS alike, x.s = y.r AS cycle
            FROM arrive x JOIN leave y ON y.s = x.r AND x.first <= y.last"""  # noqa: S608
    )
    for role in ("start", "middle", "finish"):
        duck.execute(
            f"""CREATE OR REPLACE TEMP TABLE relay_{role} AS
                SELECT {role} AS a, sum(usd) AS {role}_usd, count(*) AS {role}_paths,
                    max(alike) AS {role}_alike,
                    coalesce(sum(usd) FILTER (cycle), 0) AS {role}_cycle,
                    count(DISTINCT start) AS {role}_starts, count(DISTINCT finish) AS {role}_ends
                FROM relay GROUP BY {role}"""  # noqa: S608
        )


def communities(duck: duckdb.DuckDBPyConnection) -> None:
    """Split the network into groups that mostly pay each other, and describe each group."""
    found = duck.execute("SELECT s, r, ln(1 + usd) AS weight FROM edge").fetchnumpy()
    names, codes = np.unique(np.r_[found["s"], found["r"]], return_inverse=True)
    half = len(found["s"])
    graph = igraph.Graph(n=len(names), edges=np.c_[codes[:half], codes[half:]], directed=False)
    graph.es["weight"] = found["weight"]
    graph.simplify(combine_edges="sum")
    igraph.set_random_number_generator(random.Random(7))  # noqa: S311
    split = graph.community_leiden(objective_function="modularity", weights="weight")
    duck.register("group_view", {"a": names, "c": np.asarray(split.membership)})
    duck.execute(
        """CREATE OR REPLACE TEMP TABLE member AS SELECT a::INTEGER AS a, c FROM group_view;
           CREATE OR REPLACE TEMP TABLE community AS
           WITH inside AS (
                SELECT x.c, count(*) AS edges, sum(e.usd) AS usd, sum(e.ach) / sum(e.n) AS ach,
                    max(e.usd) AS top, count(DISTINCT e.s) AS payers, count(DISTINCT e.r) AS paid
                FROM edge e JOIN member x ON x.a = e.s JOIN member y ON y.a = e.r AND y.c = x.c
                GROUP BY x.c),
            size AS (SELECT c, count(*) AS people FROM member GROUP BY c)
           SELECT m.a, people AS c_people, edges / people AS c_density, usd AS c_usd, ach AS c_ach,
                top / usd AS c_top, payers / people AS c_payers, paid / people AS c_paid
           FROM member m JOIN size USING (c) LEFT JOIN inside USING (c)"""
    )
    duck.unregister("group_view")


def neighbours(duck: duckdb.DuckDBPyConnection) -> None:
    """What the accounts on the other side look like."""
    for name, own, other in (("no", "s", "r"), ("ni", "r", "s")):
        duck.execute(
            f"""CREATE OR REPLACE TEMP TABLE around_{name} AS
                SELECT e.{own} AS a, avg(coalesce(o_people, 0)) AS {name}_o_people,
                    avg(coalesce(i_people, 0)) AS {name}_i_people,
                    max(coalesce(o_people, 0)) AS {name}_o_most,
                    max(coalesce(i_people, 0)) AS {name}_i_most,
                    avg(coalesce(o_ach, 0)) AS {name}_o_ach, avg(coalesce(i_ach, 0)) AS {name}_i_ach,
                    avg(least(coalesce(o_usd, 0), coalesce(i_usd, 0))
                        / greatest(coalesce(o_usd, 0), coalesce(i_usd, 0))) AS {name}_balance
                FROM edge e LEFT JOIN side_o o ON o.a = e.{other} LEFT JOIN side_i i ON i.a = e.{other}
                GROUP BY e.{own}"""  # noqa: S608, E501
        )


def pairs(duck: duckdb.DuckDBPyConnection, day: int) -> None:
    """How the two accounts of a payment are already connected through others."""
    first = FIRST_MINUTE + (day - 1) * MINUTES_PER_DAY
    duck.execute(
        f"""CREATE OR REPLACE TEMP TABLE asked AS SELECT DISTINCT s, r FROM pay
            WHERE minute >= {first} AND minute < {first + MINUTES_PER_DAY} AND s <> r;
            CREATE OR REPLACE TEMP TABLE near AS SELECT s, r, usd FROM edge
            QUALIFY row_number() OVER (PARTITION BY s ORDER BY last DESC, r) <= 100
                AND row_number() OVER (PARTITION BY r ORDER BY last DESC, s) <= 100"""  # noqa: S608
    )
    joins = {
        "through": "near x ON x.s = p.s JOIN near y ON y.s = x.r AND y.r = p.r",
        "back": "near x ON x.s = p.r JOIN near y ON y.s = x.r AND y.r = p.s",
        "same_payers": "near x ON x.r = p.s JOIN near y ON y.s = x.s AND y.r = p.r",
        "same_paid": "near x ON x.s = p.s JOIN near y ON y.r = x.r AND y.s = p.r",
    }
    for name, join in joins.items():
        duck.execute(
            f"""CREATE OR REPLACE TEMP TABLE pair_{name} AS
                SELECT p.s, p.r, count(*) AS p_{name}, sum(least(x.usd, y.usd)) AS p_{name}_usd
                FROM asked p JOIN {join} GROUP BY p.s, p.r"""  # noqa: S608
        )
    tables = " ".join(f"LEFT JOIN pair_{name} USING (s, r)" for name in joins)
    names = ", ".join(
        f"coalesce(p_{n}, 0)::FLOAT AS p_{n}, coalesce(p_{n}_usd, 0)::FLOAT AS p_{n}_usd"
        for n in joins
    )
    duck.execute(
        f"""CREATE OR REPLACE TEMP TABLE pair_out AS
            SELECT p.s, p.r, {names}, e.n::FLOAT AS p_n, e.usd::FLOAT AS p_usd,
                ((e.last - e.first) / 60.0)::FLOAT AS p_span, (e.ach / e.n)::FLOAT AS p_ach
            FROM asked p {tables} LEFT JOIN edge e USING (s, r)"""  # noqa: S608
    )


def snapshot(duck: duckdb.DuckDBPyConnection, day: int, last_day: int, output: Path) -> None:
    """Save every account as seen at the end of a day, and the pairs that may need this view.

    A payment on day d uses snapshot d - 1 when scored live, and d or d + 1 for a second look.
    """
    close = FIRST_MINUTE + day * MINUTES_PER_DAY
    one_step(duck, close)
    flows(duck)
    pass_through(duck)
    communities(duck)
    neighbours(duck)
    parts = ["side_o", "side_i", *(f"flow_{w}{h}" for w in "fb" for h in range(2, HOPS + 1)),
             "relay_start", "relay_middle", "relay_finish", "community", "around_no",
             "around_ni"]  # fmt: skip
    joined = " ".join(f"LEFT JOIN {part} USING (a)" for part in parts)
    duck.execute(
        f"""COPY (SELECT a, COLUMNS(* EXCLUDE (a))::FLOAT FROM
                (SELECT * FROM (SELECT DISTINCT a FROM member) {joined}) ORDER BY a)
            TO '{(output / f"accounts_{day}.parquet").as_posix()}' (FORMAT parquet)"""  # noqa: S608
    )
    for delay in (0, 1, 2):
        paid_on = day + 1 - delay
        if 1 <= paid_on <= last_day:
            pairs(duck, paid_on)
            target = (output / f"pairs_{paid_on}_{delay}.parquet").as_posix()
            duck.execute(f"COPY pair_out TO '{target}' (FORMAT parquet)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--last", type=int, default=18)
    parser.add_argument("--input", type=Path, default=Path("data/processed"))
    parser.add_argument("--output", type=Path, default=FOLDER)
    parser.add_argument("--memory", default="6GB")
    parser.add_argument("--threads", type=int, default=8)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with duckdb.connect() as duck:
        duck.execute(f"SET memory_limit = '{args.memory}'; SET threads = {args.threads}")
        duck.execute("SET temp_directory = 'data/tmp'; SET preserve_insertion_order = false")
        load_payments(duck, args.input / "transactions.parquet", args.input / "accounts.parquet")
        for day in range(args.first, args.last + 1):
            started = time.perf_counter()
            snapshot(duck, day, args.last, args.output)
            print(f"Day {day}: {time.perf_counter() - started:.0f} s", flush=True)


if __name__ == "__main__":
    main()
