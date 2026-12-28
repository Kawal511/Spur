"""Join features with labels for training and evaluation. Only jobs on the host may use this.

Training starts on day 3. On days 1 and 2 every account looks new, because the data has just begun,
so those days are used only as history (D-034).
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np

from ml.catalog import NAMES, SOURCES

ROOT = Path("data")
LABEL_FILE = Path("data/restricted/laundering_transactions.parquet")
FIRST_MINUTE = 27_699_840
MINUTES_PER_DAY = 1440
TRAIN, TUNE, CHOOSE, TEST, TAIL = (3, 6), (7, 7), (8, 8), (9, 10), (11, 18)


@dataclass(frozen=True)
class Table:
    """Rows in time order. Day 1 is 1 September 2022."""

    ids: np.ndarray
    day: np.ndarray
    x: np.ndarray
    y: np.ndarray

    def days(self, period: tuple[int, int]) -> np.ndarray:
        return (self.day >= period[0]) & (self.day <= period[1])


def load_table(root: Path = ROOT, period: tuple[int, int] = (1, 18)) -> Table:
    """Read one feature file at a time, so the columns never need twice the memory."""
    first = FIRST_MINUTE + (period[0] - 1) * MINUTES_PER_DAY
    last = FIRST_MINUTE + period[1] * MINUTES_PER_DAY - 1
    folder = root / "processed"
    with duckdb.connect() as duck:
        duck.execute(
            """CREATE TABLE chosen AS
               SELECT f.transaction_id, f.minute, l.transaction_id IS NOT NULL AS label
               FROM read_parquet(?) f LEFT JOIN read_parquet(?) l USING (transaction_id)
               WHERE f.minute BETWEEN ? AND ? ORDER BY f.transaction_id""",
            [
                (folder / "features.parquet").as_posix(),
                (root / "restricted" / LABEL_FILE.name).as_posix(),
                first,
                last,
            ],
        )
        rows = duck.execute("SELECT * FROM chosen ORDER BY transaction_id").fetchnumpy()
        x = np.empty((len(rows["label"]), len(NAMES)), dtype=np.float32)
        position = 0
        for source, module in SOURCES.items():
            for start in range(0, len(module.NAMES), 20):
                names = module.NAMES[start : start + 20]
                columns = duck.execute(
                    f"""SELECT {", ".join("f." + name for name in names)}
                        FROM chosen JOIN read_parquet(?) f USING (transaction_id)
                        ORDER BY transaction_id""",  # noqa: S608
                    [(folder / f"{source}.parquet").as_posix()],
                ).fetchnumpy()
                for name in names:
                    x[:, position] = np.ma.filled(columns.pop(name), np.nan)
                    position += 1
    day = (rows["minute"] - FIRST_MINUTE) // MINUTES_PER_DAY + 1
    return Table(rows["transaction_id"], day, x, rows["label"].astype(np.int8))
