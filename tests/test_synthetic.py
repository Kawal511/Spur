from pathlib import Path

import pytest

from conftest import FAN_IN, NORMAL, write_dataset
from data_tools import load, synthetic
from spur.db.connection import connect

SYNTHETIC_TABLES = ["entity_profiles", "payment_notes", "watchlist"]


def snapshot(db_name: str) -> list[list[tuple]]:
    with connect("app", db_name) as conn:
        return [
            conn.execute(f"SELECT * FROM core.{table} ORDER BY 1").fetchall()  # noqa: S608
            for table in SYNTHETIC_TABLES
        ]


def test_same_seed_gives_the_same_output(loaded: str) -> None:
    before = snapshot(loaded)
    assert all(before)
    synthetic.generate(loaded)
    assert snapshot(loaded) == before


def test_output_does_not_depend_on_labels(
    loaded: str, dataset: load.Dataset, output_dir: Path, tmp_path: Path
) -> None:
    before = snapshot(loaded)
    flipped = [row[:-1] + ("0" if row.endswith("1") else "1") for row in [*NORMAL, *FAN_IN]]
    changed = write_dataset(tmp_path / "raw", flipped, flipped[:1])
    try:
        load.load(changed, tmp_path / "out", loaded)
        synthetic.generate(loaded)
        assert snapshot(loaded) == before
    finally:
        load.load(dataset, output_dir, loaded)
        synthetic.generate(loaded)


@pytest.mark.parametrize("kind", [name for name in synthetic.VARIATIONS if name != "exact"])
@pytest.mark.parametrize("name", ["Omar Barachenko", "Noor Ore", "Hana Selulund"])
def test_variations_change_the_name(kind: str, name: str) -> None:
    assert synthetic.VARIATIONS[kind](name) != name


def test_spelling_variations_are_the_expected_ones() -> None:
    assert synthetic.transliterate("Omar Barachenko") == "Omar Baratchenko"
    assert synthetic.transliterate("Hana Selulund") == "Hana Seelulund"
    assert synthetic.mistype("Hana Selulund") == "Hana Sleulund"
    assert synthetic.reorder("Hana Selulund") == "Selulund, Hana"
    assert synthetic.abbreviate("Hana Selulund") == "H. Selulund"
