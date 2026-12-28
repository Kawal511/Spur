"""Join features with labels for training and evaluation. Only jobs on the host may use this."""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np

from ml.features import NAMES

FEATURE_FILE = Path("data/processed/features.parquet")
LABEL_FILE = Path("data/restricted/laundering_transactions.parquet")
FIRST_MINUTE = 27_699_840
MINUTES_PER_DAY = 1440
TRAIN, TUNE, CHOOSE, TEST, TAIL = (1, 6), (7, 7), (8, 8), (9, 10), (11, 18)


@dataclass(frozen=True)
class Table:
    """Rows in time order. Day 1 is 1 September 2022."""

    ids: np.ndarray
    day: np.ndarray
    x: np.ndarray
    y: np.ndarray

    def days(self, period: tuple[int, int]) -> np.ndarray:
        return (self.day >= period[0]) & (self.day <= period[1])


def load_table(
    features: Path = FEATURE_FILE, labels: Path = LABEL_FILE, period: tuple[int, int] = (1, 18)
) -> Table:
    first = FIRST_MINUTE + (period[0] - 1) * MINUTES_PER_DAY
    last = FIRST_MINUTE + period[1] * MINUTES_PER_DAY - 1
    with duckdb.connect() as duck:
        columns = duck.execute(
            """SELECT f.*, l.transaction_id IS NOT NULL AS label
                FROM read_parquet(?) f LEFT JOIN read_parquet(?) l USING (transaction_id)
                WHERE f.minute BETWEEN ? AND ? ORDER BY f.transaction_id""",  # noqa: S608
            [features.as_posix(), labels.as_posix(), first, last],
        ).fetchnumpy()
    x = np.empty((len(columns["label"]), len(NAMES)), dtype=np.float32)
    for position, name in enumerate(NAMES):
        x[:, position] = np.ma.filled(columns.pop(name), np.nan)
    day = (columns["minute"] - FIRST_MINUTE) // MINUTES_PER_DAY + 1
    return Table(columns["transaction_id"], day, x, columns["label"].astype(np.int8))
