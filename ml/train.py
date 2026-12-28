"""Train the final models on days 3 to 6, and choose between them using days 7 and 8.

Days 9 and 10 are never loaded here. Run ml.catalog and ml.gnn first.
"""

import argparse
import json
import pickle
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np
import torch
import xgboost as xgb
from sklearn.linear_model import LogisticRegression

from ml import data, gnn, metrics, models
from ml.catalog import NAMES, NAMES_WITHOUT_PAYMENT_TYPE

FOLDER = Path("data/models")
ALERTS_PER_DAY = 500
BLENDS = {
    "two_trees": ("xgboost", "lightgbm"),
    "hybrid": ("xgboost", "gnn"),
    "all_three": ("xgboost", "lightgbm", "gnn"),
}
Scores = dict[str, np.ndarray]


def scheme_groups(ids: np.ndarray, root: Path = data.ROOT) -> np.ndarray:
    """Give payments of one scheme the same group, and every other payment its own."""
    with duckdb.connect() as duck:
        rows = duck.execute(
            "SELECT transaction_id, scheme_id FROM read_parquet(?)",
            [(root / "restricted" / "scheme_transactions.parquet").as_posix()],
        ).fetchall()
    scheme = dict(rows)
    groups = ids.astype(np.int64).copy()
    for position in np.flatnonzero(np.isin(ids, list(scheme))):
        groups[position] = -scheme[int(ids[position])]
    return groups


def gnn_scores(period: tuple[int, int], root: Path = data.ROOT) -> np.ndarray:
    """The average score of the networks trained with different seeds."""
    folder = root / "processed"
    device = "cuda" if torch.cuda.is_available() else "cpu"
    graph, _ = gnn.load_graph(folder / "transactions.parquet", folder / "accounts.parquet", device)
    states = torch.load(FOLDER / "gnn.pt", weights_only=True)["states"]
    rows = gnn.rows_in(graph, period)
    total = np.zeros(len(rows))
    for state in states:
        model = gnn.BackwardGNN(graph.traits.shape[1]).to(device)
        model.load_state_dict(state)
        total += gnn.score_gnn(model, graph, rows)
    del graph, model
    torch.cuda.empty_cache()
    return total / len(states)


def blend(parts: list[np.ndarray], weights: list[float]) -> np.ndarray:
    return sum((w * p for w, p in zip(weights, parts, strict=False)), np.zeros(len(parts[0])))


def add_blends(scores: Scores, weights: dict[str, list[float]]) -> None:
    for name, parts in BLENDS.items():
        scores[name] = blend([scores[part] for part in parts], weights[name])


def fit_blend(parts: list[np.ndarray], y: np.ndarray) -> list[float]:
    model = LogisticRegression(alpha=1e-3, tol=1e-10).fit(np.stack(parts, 1), y)
    return [float(v) for v in model.coef_[0]]


def probability(margin: np.ndarray, calibration: list[float]) -> np.ndarray:
    return 1 / (1 + np.exp(-(calibration[0] * margin + calibration[1])))


def share(y: np.ndarray, rows: np.ndarray) -> float:
    """Share of laundering in some rows, or 0 if there are none."""
    return float(y[rows].mean()) if rows.any() else 0.0


def train_trees(table: data.Table) -> None:
    """The slow part: three tree models, sized on day 7."""
    train, tune = table.days(data.TRAIN), table.days(data.TUNE)
    x, y, x_7, y_7 = table.x[train], table.y[train], table.x[tune], table.y[tune]
    keep = [models.COLUMN[name] for name in NAMES_WITHOUT_PAYMENT_TYPE]
    models.train_xgboost(x, y, x_7, y_7, NAMES).save_model(FOLDER / "xgboost.json")
    models.train_lightgbm(x, y, x_7, y_7, NAMES).save_model(FOLDER / "lightgbm.txt")
    models.train_xgboost(x[:, keep], y, x_7[:, keep], y_7, NAMES_WITHOUT_PAYMENT_TYPE).save_model(
        FOLDER / "xgboost_without_payment_type.json"
    )


def choose(table: data.Table) -> None:
    """Weights come from day 7. The choice, calibration and threshold come from day 8.

    A model with more parts is chosen only if its gain has an interval above zero.
    """
    train, tune, last = (table.days(p) for p in (data.TRAIN, data.TUNE, data.CHOOSE))
    x, y = table.x[train], table.y[train]
    late = tune | last
    x_late, y_late, ids_late = table.x[late], table.y[late], table.ids[late]
    on_7, on_8 = tune[late], last[late]
    keep = [models.COLUMN[name] for name in NAMES_WITHOUT_PAYMENT_TYPE]
    logistic = models.Logistic().fit(x, y)
    trees = xgb.Booster(model_file=FOLDER / "xgboost.json")
    blind = xgb.Booster(model_file=FOLDER / "xgboost_without_payment_type.json")
    light = lgb.Booster(model_file=FOLDER / "lightgbm.txt")
    rates = {n: share(y, x[:, c] == 1) for n, c in models.COLUMN.items() if n[:3] == "is_"}
    scores: Scores = {
        "volume": models.volume_score(x_late),
        "payment_type": models.payment_type_score(x_late, x, y),
        "rules": models.rules_score(x_late),
        "logistic": logistic.score(x_late),
        "xgboost_without_payment_type": models.score_xgboost(blind, x_late[:, keep]),
        "lightgbm": models.score_lightgbm(light, x_late),
        "gnn": gnn_scores((7, 8)),
        "xgboost": models.score_xgboost(trees, x_late),
    }
    weights = {
        name: fit_blend([scores[part][on_7] for part in parts], y_late[on_7])
        for name, parts in BLENDS.items()
    }
    add_blends(scores, weights)
    y_8, groups = y_late[on_8], scheme_groups(ids_late[on_8])

    def gain(new: str, old: str) -> dict:
        return metrics.improvement(y_8, scores[new][on_8], scores[old][on_8], groups)

    gains = {name: gain(name, "xgboost") for name in ("gnn", "lightgbm", *BLENDS)}
    gains["all_three_over_hybrid"] = gain("all_three", "hybrid")
    chosen = "hybrid" if gains["hybrid"]["interval"][0] > 0 else "xgboost"
    if chosen == "hybrid" and gains["all_three_over_hybrid"]["interval"][0] > 0:
        chosen = "all_three"
    margin = scores[chosen][on_8]
    platt = LogisticRegression(alpha=1e-6, tol=1e-10).fit(margin[:, None], y_8)
    calibration = [float(platt.coef_[0][0]), float(platt.intercept_[0])]
    choice = {
        "chosen": chosen,
        "weights": weights,
        "calibration": calibration,
        "threshold": float(np.sort(probability(margin, calibration))[-ALERTS_PER_DAY]),
        "alerts_per_day": ALERTS_PER_DAY,
        "margin_thresholds": {
            name: float(np.sort(s[on_8])[-ALERTS_PER_DAY]) for name, s in scores.items()
        },
        "payment_type_rates": rates,
        "gain_on_day_8": gains,
        "trees": {"xgboost": trees.num_boosted_rounds(), "lightgbm": light.num_trees()},
        "pr_auc": {
            name: {
                "day_7": metrics.pr_auc(y_late[on_7], s[on_7]),
                "day_8": metrics.pr_auc(y_8, s[on_8]),
            }
            for name, s in scores.items()
        },
    }  # fmt: skip
    (FOLDER / "logistic.pkl").write_bytes(pickle.dumps(logistic))
    (FOLDER / "choice.json").write_text(
        json.dumps(choice, indent=2, allow_nan=False), encoding="utf-8"
    )
    print(json.dumps(choice, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--choose-only", action="store_true", help="reuse the saved tree models")
    table = data.load_table(period=(data.TRAIN[0], data.CHOOSE[1]))
    if not parser.parse_args().choose_only:
        train_trees(table)
    choose(table)


if __name__ == "__main__":
    main()
