"""A small hand-made dataset, loaded into a separate spur_test database."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest
from psycopg import errors

import story
from data_tools import load, synthetic
from spur.db import setup
from spur.db.connection import connect

SUFFIX = os.environ.get("SPUR_TEST_SUFFIX", "")
TEST_DB = f"spur_test{SUFFIX}"

ACCOUNTS = """\
Bank Name,Bank ID,Account Number,Entity ID,Entity Name
Bank Ten,10,A1,E1,Corporation #1
Bank Ten,10,A2,E2,Partnership #2
Bank Twenty,20,A1,E3,Sole Proprietorship #3
Bank Twenty,20,A3,E4,Individual #4
"""
FAN_IN = [
    "2022/09/01 10:00,010,A2,0020,A1,100.00,Euro,100.00,Euro,ACH,1",
    "2022/09/12 10:00,0020,A3,020,A1,200.00,Euro,200.00,Euro,ACH,1",
]
NORMAL = [
    "2022/09/01 09:00,010,A1,010,A1,5.00,US Dollar,5.00,US Dollar,Reinvestment,0",
    "2022/09/02 09:00,010,A1,020,A1,0.000001,Bitcoin,7.50,US Dollar,Bitcoin,0",
    "2022/09/03 09:00,010,A1,020,A3,9.00,Rupee,9.00,Rupee,Cheque,0",
]


def write_dataset(folder: Path, transactions: list[str], pattern_rows: list[str]) -> load.Dataset:
    folder.mkdir(parents=True, exist_ok=True)
    data = load.Dataset(
        folder / "trans.csv",
        folder / "accounts.csv",
        folder / "patterns.txt",
        datetime(2022, 9, 11),
    )
    data.transactions.write_text("\n".join([load.TRANSACTION_HEADER, *transactions, ""]))
    data.accounts.write_text(ACCOUNTS)
    block = ["BEGIN LAUNDERING ATTEMPT - FAN-IN:  Max 2-degree Fan-In", *pattern_rows]
    data.patterns.write_text("\n".join([*block, "END LAUNDERING ATTEMPT - FAN-IN", ""]))
    return data


@contextmanager
def temporary_database(name: str) -> Iterator[str]:
    """Create an empty database with every table and role, and drop it afterwards."""
    with connect("owner", autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")
    setup.main(name)
    yield name
    with connect("owner", autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture(scope="session")
def test_db() -> Iterator[str]:
    with temporary_database(TEST_DB) as name:
        yield name


@pytest.fixture(scope="session")
def story_db() -> Iterator[str]:
    """The example case from the specification, in a database of its own."""
    with temporary_database(f"spur_story_test{SUFFIX}") as name:
        story.create(name)
        yield name


@pytest.fixture
def story_case(story_db: str) -> Iterator[int]:
    """The case number, with everything that a test did to the case removed afterwards."""
    yield story.CASE
    story.reset(story_db)


@pytest.fixture(scope="session")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> load.Dataset:
    return write_dataset(tmp_path_factory.mktemp("raw"), [*NORMAL, *FAN_IN], FAN_IN)


@pytest.fixture(scope="session")
def output_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("out")


@pytest.fixture(scope="session")
def loaded(test_db: str, dataset: load.Dataset, output_dir: Path) -> str:
    """Shared by the whole run: a test that changes the data must put it back."""
    load.load(dataset, output_dir, test_db)
    synthetic.generate(test_db)
    return test_db


@pytest.fixture(scope="session")
def full_db() -> str:
    """The main database, only when HI-Small and its synthetic data are present."""
    with connect("pipeline") as conn:
        try:
            ready = conn.execute(
                "SELECT count(*) FROM core.data_loads WHERE file_name LIKE 'HI-Small%'"
            ).fetchone()[0]
        except errors.UndefinedTable:
            ready = 0
    if ready != 3:
        pytest.skip("HI-Small is not loaded")
    return "spur"
