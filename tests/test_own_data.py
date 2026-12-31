"""Connecting other people's data: another shape, clear errors, nothing deleted by accident."""

import json
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from conftest import SUFFIX, temporary_database
from own_data import __main__ as commands
from own_data import example, model, read
from own_data.settings import DataError, Settings, read_settings
from spur.currency import loaded_rates
from spur.db.connection import connect
from spur.tools.snapshot import load_snapshot
from spur.tools.toolbox import Toolbox


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("own")
    example.write(folder, size=200, days=40)
    return folder


@pytest.fixture(scope="module")
def database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Commands read the database name from the environment, so it changes for this file only."""
    target = tmp_path_factory.mktemp("made")
    with (
        temporary_database(f"spur_own_test{SUFFIX}") as name,
        pytest.MonkeyPatch.context() as patch,
    ):
        patch.setenv("SPUR_DB_NAME", name)
        patch.setattr(Settings, "folder", property(lambda self: target / self.name))
        loaded_rates.cache_clear()
        yield name
        loaded_rates.cache_clear()
        patch.undo()


def settings_with(files: Path, *changes: tuple[str, str]) -> Settings:
    text = example.SETTINGS
    for old, new in changes:
        assert old in text
        text = text.replace(old, new)
    path = files / "changed.toml"
    path.write_text(text, encoding="utf-8")
    return read_settings(path)


@pytest.fixture(scope="module")
def trained(files: Path, database: str) -> str:
    settings = read_settings(files / "settings.toml")
    commands.load(settings, replace=False)
    commands.train(settings)
    commands.cases(settings)
    return database


def test_dates_amounts_and_types_of_another_country_are_understood(trained: str) -> None:
    with connect("pipeline", trained) as conn:
        first = conn.execute(
            """SELECT occurred_at, payment_format, paid_currency FROM core.transactions
               ORDER BY transaction_id LIMIT 1"""
        ).fetchone()
        types = {
            r[0] for r in conn.execute("SELECT DISTINCT payment_format FROM core.transactions")
        }
        largest = conn.execute("SELECT max(amount_paid) FROM core.transactions").fetchone()[0]
        synthetic = conn.execute("SELECT bool_and(synthetic) FROM core.data_loads").fetchone()[0]
    assert (first[0].year, first[0].month, first[0].day) == (2025, 3, 1)
    assert types == {"ACH", "Wire", "Credit Card", "Cash"}
    assert first[2] in ("EUR", "CHF")
    assert 50_000 < largest < 1_000_000
    assert synthetic


def test_labels_stay_out_of_reach_of_the_agents(trained: str, files: Path) -> None:
    with connect("agent", trained) as conn:
        assert not conn.execute(
            "SELECT has_schema_privilege(current_user, 'ground_truth', 'usage')"
        ).fetchone()[0]
    folder = read_settings(files / "settings.toml").folder / "processed"
    with duckdb.connect() as duck:
        for path in folder.glob("*.parquet"):
            query = f"DESCRIBE SELECT * FROM read_parquet('{path.as_posix()}')"  # noqa: S608
            names = [row[0] for row in duck.execute(query).fetchall()]
            assert not {"label", "laundering", "source_row"} & set(names), path.name


def test_the_model_is_tested_once_and_brings_its_own_past_cases(trained: str) -> None:
    with connect("app", trained) as conn:
        kind, metrics = conn.execute("SELECT kind, metrics FROM ops.model_versions").fetchone()
        cases, facts = conn.execute(
            "SELECT (SELECT count(*) FROM ops.cases), (SELECT count(*) FROM ops.case_facts)"
        ).fetchone()
    assert kind in ("xgboost", "two_trees") and metrics["measured"]
    assert metrics["fresh"]["laundering"] > 0
    assert [band["below"] for band in metrics["past_cases"]] == list(model.BANDS)
    assert cases == facts > 0


def test_unknown_customer_details_are_called_unknown(trained: str) -> None:
    toolbox = Toolbox(load_snapshot(1, db_name=trained))
    account = min(toolbox.data.members)
    facts = toolbox.run("customer_profile", {"account": f"A-{account}"}).facts
    assert facts["customer_since"] == "unknown" and facts["size_band"] == "unknown"
    assert toolbox.run("check_watchlist", {}).facts["owners_checked"] > 0


def test_loaded_data_is_never_replaced_without_asking(trained: str, files: Path) -> None:
    with pytest.raises(DataError, match="--replace"):
        commands.load(read_settings(files / "settings.toml"), replace=False)
    with connect("app", trained) as conn:
        assert conn.execute("SELECT count(*) FROM ops.cases").fetchone()[0] > 0


def test_without_known_laundering_fixed_rules_are_used(files: Path, trained: str) -> None:
    settings = settings_with(
        files, ('label = "Reported"\n', ""), ('name = "example"', 'name = "nothing-known"')
    )
    commands.load(settings, replace=True)
    commands.train(settings)
    commands.cases(settings)
    with connect("app", trained) as conn:
        found = conn.execute("SELECT kind, metrics FROM ops.model_versions").fetchall()
        reasons = conn.execute("SELECT reasons FROM ops.alerts").fetchall()
    assert found == [("rules", {"chosen": "rules", "measured": False, "past_cases": []})]
    assert all(row[0] and row[0][0]["text"] for row in reasons)
    assert "not a chance" in (settings.folder / "report.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (("Booking date", "Buchung"), "no column named Buchung"),
        (("decimal_comma = true", "decimal_comma = false"), "amount that cannot be read"),
        (("%d.%m.%Y", "%m.%d.%Y"), "time that cannot be read"),
        (("CHF = 0.88\n", ""), "for: CHF"),
        (('synthetic = true', 'speed = 1'), "speed: Extra inputs"),
        (('file = "payments.csv"', 'file = "gone.csv"'), "does not exist"),
        (('file = "payments.csv"', 'query = "SELECT 1"'), "SPUR_SOURCE_URL"),
    ],
)  # fmt: skip
def test_problems_are_named(
    files: Path, change: tuple[str, str], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SPUR_SOURCE_URL", "")
    with pytest.raises(DataError, match=message), duckdb.connect() as duck:
        read.build(duck, settings_with(files, change))


@pytest.mark.parametrize(
    ("text", "comma", "expected"),
    [
        ("1234.5", False, 1234.5), ("1,234.50", False, 1234.5), ("1,5", False, None),
        ("1.234,50", True, 1234.5), ("1,5", True, 1.5), ("1.5", True, None),
        ("-3", False, None), ("ten", False, None), ("", False, None),
    ],
)  # fmt: skip
def test_unclear_amounts_are_refused(text: str, comma: bool, expected: float | None) -> None:
    with duckdb.connect() as duck:
        found = duck.execute(f"SELECT {read.number('t', comma)} FROM (SELECT ? AS t)", [text])  # noqa: S608
        value = found.fetchone()[0]
    assert (None if value is None else float(value)) == expected


def test_column_names_cannot_run_code(files: Path) -> None:
    trick = 'Amount" FROM read_csv(1); DROP TABLE x; --'
    with pytest.raises(DataError, match="no column named"), duckdb.connect() as duck:
        read.build(duck, settings_with(files, ('"Amount"', json.dumps(trick))))


def test_hidden_characters_are_removed_from_names() -> None:
    with duckdb.connect() as duck:
        query = f"SELECT {read.text('t')} FROM (SELECT ? AS t)"  # noqa: S608
        found = duck.execute(query, ["A\u200bB\n\tC\u202e" + "x" * 200]).fetchone()[0]
    assert found.startswith("A B C x") and len(found) == read.LONGEST_TEXT


def test_a_query_reads_a_database_and_cannot_change_it(
    files: Path, trained: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connect("owner", trained) as conn:
        info = conn.info
        url = f"postgresql://{info.user}:{info.password}@{info.host}:{info.port}/{trained}"
    monkeypatch.setenv("SPUR_SOURCE_URL", url)
    columns = """SELECT occurred_at AS "Booking date", from_account_id AS "Debtor IBAN",
        to_account_id AS "Creditor IBAN", 'x' AS "Debtor bank", 'x' AS "Creditor bank",
        amount_paid AS "Amount", 'EUR' AS "Ccy", 'SEPA' AS "Scheme", '' AS "Remittance",
        'nein' AS "Reported" FROM core.transactions"""
    changes = [
        ('time_format = "%d.%m.%Y %H:%M"\ndecimal_comma = true\n', ""),
        ('[accounts]\nfile = "customers.csv"', '[accounts]\nfile = "customers.csv"'),
    ]
    good = settings_with(files, ('file = "payments.csv"', f"query = '''{columns}'''"), *changes)
    with duckdb.connect() as duck:
        assert dict(read.build(duck, good).lines)["Payments"] != "0"
    bad = settings_with(
        files, ('file = "payments.csv"', 'query = "DELETE FROM core.banks RETURNING *"'), *changes
    )
    with pytest.raises(DataError, match="read-only"), duckdb.connect() as duck:
        read.build(duck, bad)
