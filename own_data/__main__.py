"""Connect Spur to your own payments. Guide: own_data/README.md

start    write a settings file to fill in
example  write a small made-up dataset with its settings, to try the commands
check    read your data and report problems, without changing anything
load     put the data into the database
train    train a risk model on it and create the alerts
cases    group the alerts into cases
all      load, train and cases, one after the other
"""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import duckdb

from data_tools.load import store, write_parquet
from own_data import example, model, read
from own_data.settings import DataError, Settings, read_settings
from spur.cases.build import build as build_cases
from spur.cases.describe import describe_all
from spur.db import setup
from spur.db.connection import connect
from spur.settings import Settings as Secrets

HERE = Path(__file__).parent
SETTINGS = HERE / "settings.toml"
CLEARED = ("ops.cases", "ops.model_versions")


def show(summary: read.Summary) -> None:
    for name, value in summary.lines:
        print(f"  {name + ':':<18} {value}")
    for warning in summary.warnings:
        print(f"  Note: {warning}")


def check(settings: Settings) -> None:
    with duckdb.connect() as duck:
        show(read.build(duck, settings))
    print("The data can be loaded. Next: python -m own_data load")


def refuse_full_database(replace: bool) -> None:
    """Loading replaces everything, so an existing dataset is only removed when asked."""
    name = Secrets().db_name
    with connect("owner") as conn:
        payments = conn.execute("SELECT count(*) FROM core.transactions").fetchone()[0]
        cases = conn.execute("SELECT count(*) FROM ops.cases").fetchone()[0]
    if payments and not replace:
        raise DataError(
            f"The database {name} already holds {payments:,} payments and {cases:,} cases. Put a "
            "new name in SPUR_DB_NAME to keep them, or add --replace to delete them with all "
            "their reports, decisions and history"
        )


def load(settings: Settings, replace: bool) -> None:
    with duckdb.connect() as duck:
        summary = read.build(duck, settings)
        setup.main()
        refuse_full_database(replace)
        write_parquet(duck, settings.folder)
        rates = dict(duck.execute("SELECT name, units_per_usd FROM core.currencies").fetchall())
        target = settings.folder / "processed" / "currencies.json"
        target.write_text(json.dumps(rates), encoding="utf-8")
        store(duck, read.OWN_TABLES, summary.sources, None, CLEARED, settings.synthetic)
    show(summary)
    print(f"Loaded into the database {Secrets().db_name}. Next: python -m own_data train")


def train(settings: Settings) -> None:
    if not (settings.folder / "processed" / "transactions.parquet").exists():
        raise DataError("Load the data first: python -m own_data load")
    from ml import catalog

    catalog.build(settings.folder)
    version, results, laundering = model.train(settings)
    if results["measured"]:
        print(f"Trained {version}. Known laundering per period: {laundering}")
    else:
        print(f"Not enough known laundering to train ({laundering}, needed {model.NEEDED}).")
        print(f"Fixed rules made the alerts instead: {version}")
    print(f"{results['alerts']:,} alerts. Results: {settings.folder / 'report.md'}")
    print("Next: python -m own_data cases")


def cases(_: Settings) -> None:
    version, added = build_cases()
    print(f"{version}: {added:,} cases added, {describe_all():,} described")
    print("Restart the app to use the new data: docker compose up -d --force-recreate api worker")


def start() -> None:
    if SETTINGS.exists():
        raise DataError(f"{SETTINGS} already exists, so nothing was changed")
    shutil.copy(HERE / "settings.example.toml", SETTINGS)
    print(f"Created {SETTINGS}. Fill it in, then run: python -m own_data check")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m own_data", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )  # fmt: skip
    commands = ("start", "example", "check", "load", "train", "cases", "all")
    parser.add_argument("command", choices=commands)
    parser.add_argument("--settings", type=Path, default=SETTINGS)
    parser.add_argument("--replace", action="store_true", help="delete the data that is loaded now")
    options = parser.parse_args()
    began = time.perf_counter()
    try:
        if options.command == "start":
            return start()
        if options.command == "example":
            return example.write()
        settings = read_settings(options.settings)
        if options.command == "check":
            check(settings)
        if options.command in ("load", "all"):
            load(settings, options.replace)
        if options.command in ("train", "all"):
            train(settings)
        if options.command in ("cases", "all"):
            cases(settings)
    except DataError as error:
        sys.exit(str(error))
    print(f"Done in {time.perf_counter() - began:.0f} s")


if __name__ == "__main__":
    main()
