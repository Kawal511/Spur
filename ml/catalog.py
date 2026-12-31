"""Every feature the models use: the payment itself, its accounts' habits and its owners."""

import argparse
from pathlib import Path

from ml import features, habits, owners

SOURCES = {"features": features, "habits": habits, "owners": owners}
NAMES = [name for module in SOURCES.values() for name in module.NAMES]
SOURCE = {name: module for module in SOURCES.values() for name in module.NAMES}
PAYMENT_TYPE = {name for name in NAMES if "_ach_" in name or name.endswith("_same_type")} | (
    set(features.NAMES) - set(features.NAMES_WITHOUT_PAYMENT_TYPE)
)
NAMES_WITHOUT_PAYMENT_TYPE = [name for name in NAMES if name not in PAYMENT_TYPE]


def explain(name: str, value: float) -> str | None:
    """Say what a feature value means, or None if it would not help an analyst."""
    return SOURCE[name].explain(name, value)


def build(root: Path) -> None:
    """Write every feature file for the payments and accounts in a data folder."""
    folder = root / "processed"
    payments, accounts = folder / "transactions.parquet", folder / "accounts.parquet"
    features.build(payments, accounts, folder / "features.parquet", root / "tmp")
    habits.build(payments, folder / "habits.parquet")
    owners.build(payments, accounts, folder / "owners.parquet")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build every feature file for a dataset")
    parser.add_argument("--root", type=Path, default=Path("data"))
    build(parser.parse_args().root)


if __name__ == "__main__":
    main()
