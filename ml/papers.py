"""Score our model the way published papers do, only to compare with their F1 numbers.

Two splits of HI-Small are common, and both keep the misleading late days in the test:
by row, 60% to train, 20% to tune and 20% to test, and by whole days, 1 to 6, 7 to 8 and 9 to 18.
Nothing in the project is chosen from these results.
"""

import argparse
import json
from pathlib import Path

import numpy as np
import torch

from ml import data, gnn, metrics, models
from ml.catalog import NAMES
from ml.evaluate import score_everything
from ml.scoring import blend, fit_blend, scheme_groups
from ml.train import FOLDER

SCORES = FOLDER / "papers.npz"
RESULTS = Path("docs/reports/papers_comparison.json")
LAST_NORMAL_DAY = data.TEST[1]


def best_threshold(y: np.ndarray, score: np.ndarray) -> float:
    """The score that gives the highest F1."""
    order = np.argsort(-score, kind="stable")
    found = np.cumsum(y[order])
    f1 = 2 * found / (np.arange(1, len(y) + 1) + y.sum())
    return float(score[order][f1.argmax()])


def train() -> None:
    """Train on the first 60% of rows, from day 3, and save scores for the other 40%."""
    folder = data.ROOT / "processed"
    device = "cuda" if torch.cuda.is_available() else "cpu"
    graph, ids = gnn.load_graph(
        folder / "transactions.parquet", folder / "accounts.parquet", device
    )
    y = gnn.load_labels(ids)
    tune, test = int(len(y) * 0.6), int(len(y) * 0.8)
    history = (data.TRAIN[0] - 1) * data.MINUTES_PER_DAY
    first = int(np.searchsorted(graph.minute.cpu().numpy(), history))
    network = np.zeros(len(y) - tune)
    for seed in gnn.SEEDS:
        model, _ = gnn.train_gnn(
            graph, y, np.arange(first, tune), np.arange(tune, test), seed=seed, **gnn.SETTINGS
        )
        network += gnn.score_gnn(model, graph, np.arange(tune, len(y))) / len(gnn.SEEDS)
    del graph
    table = data.load_table(period=(data.TRAIN[0], data.TAIL[1]))
    fit, tuning, rest = (
        np.isin(table.ids, ids[part])
        for part in (slice(first, tune), slice(tune, test), slice(tune, None))
    )
    trees = models.train_xgboost(
        table.x[fit], table.y[fit], table.x[tuning], table.y[tuning], NAMES
    )  # fmt: skip
    np.savez(
        SCORES, ids=table.ids[rest], y=table.y[rest], day=table.day[rest], tuning=test - tune,
        xgboost=models.score_xgboost(trees, table.x[rest]), gnn=network,
    )  # fmt: skip


def report(
    ids: np.ndarray,
    y: np.ndarray,
    day: np.ndarray,
    tuning: np.ndarray,
    scores: dict[str, np.ndarray],
) -> dict:
    """Test every model on the rows after the tuning rows, which choose the threshold."""
    test, normal = ~tuning, ~tuning & (day <= LAST_NORMAL_DAY)
    groups = scheme_groups(ids)
    results: dict = {
        "test_days": [int(day[test].min()), int(day[test].max())],
        "tuning_days": [int(day[tuning].min()), int(day[tuning].max())],
        "payments": int(test.sum()),
        "laundering": int(y[test].sum()),
        "models": {},
    }
    for name, values in scores.items():
        threshold = best_threshold(y[tuning], values[tuning])
        results["models"][name] = {
            "pr_auc": metrics.pr_auc(y[test], values[test]),
            "papers_test": metrics.at_threshold(y[test], values[test], threshold),
            "f1_interval": metrics.interval(y[test], values[test], threshold, groups[test])["f1"],
            "without_late_days": metrics.at_threshold(y[normal], values[normal], threshold),
        }
    return results


def by_row() -> dict:
    """Weights and thresholds come from the tuning rows only."""
    saved = np.load(SCORES)
    y, day = saved["y"], saved["day"]
    tuning = np.arange(len(y)) < int(saved["tuning"])
    scores = {name: saved[name].astype(float) for name in ("xgboost", "gnn")}
    parts = list(scores.values())
    scores["hybrid"] = blend(parts, fit_blend([part[tuning] for part in parts], y[tuning]))
    return report(saved["ids"], y, day, tuning, scores)


def by_day() -> dict:
    """Our final models already fit this split: they trained on days 3 to 6."""
    choice = json.loads((FOLDER / "choice.json").read_text(encoding="utf-8"))
    period = (data.TUNE[0], data.TAIL[1])
    table = data.load_table(period=period)
    scores, _ = score_everything(table.x, choice, period, data.ROOT)
    chosen = {name: scores[name] for name in ("xgboost", "gnn", "hybrid")}
    return report(table.ids, table.y, table.day, table.day <= data.CHOOSE[1], chosen)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--score-only", action="store_true", help="reuse the saved scores")
    if not parser.parse_args().score_only:
        train()
    results = json.dumps({"by_row": by_row(), "by_day": by_day()}, indent=2, allow_nan=False)
    RESULTS.write_text(results + "\n", encoding="utf-8")
    print(results)


if __name__ == "__main__":
    main()
