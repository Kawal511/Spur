"""Train the final models on days 1 to 6, and choose between them using days 7 and 8.

Days 9 and 10 are never loaded here. Run ml.gnn first.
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
from ml.features import NAMES, NAMES_WITHOUT_PAYMENT_TYPE

FOLDER = Path("data/models")
ALERTS_PER_DAY = 500
SCHEMES = Path("data/restricted/scheme_transactions.parquet")
Scores = dict[str, np.ndarray]


def scheme_groups(ids: np.ndarray) -> np.ndarray:
    """Give payments of one scheme the same group, and every other payment its own."""
    with duckdb.connect() as duck:
        rows = duck.execute(
            "SELECT transaction_id, scheme_id FROM read_parquet(?)", [SCHEMES.as_posix()]
        ).fetchall()
    scheme = dict(rows)
    groups = ids.astype(np.int64).copy()
    for position in np.flatnonzero(np.isin(ids, list(scheme))):
        groups[position] = -scheme[int(ids[position])]
    return groups


def gnn_scores(period: tuple[int, int]) -> np.ndarray:
    folder = Path("data/processed")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    graph, _ = gnn.load_graph(folder / "transactions.parquet", folder / "accounts.parquet", device)
    model = gnn.BackwardGNN(graph.traits.shape[1]).to(device)
    model.load_state_dict(torch.load(FOLDER / "gnn.pt", weights_only=True)["state"])
    scores = gnn.score_gnn(model, graph, gnn.rows_in(graph, period))
    del graph, model
    torch.cuda.empty_cache()
    return scores


def blend(parts: list[np.ndarray], weights: list[float]) -> np.ndarray:
    return sum((w * p for w, p in zip(weights, parts, strict=False)), np.zeros(len(parts[0])))


def fit_blend(parts: list[np.ndarray], y: np.ndarray) -> list[float]:
    model = LogisticRegression(alpha=1e-3, tol=1e-10).fit(np.stack(parts, 1), y)
    return [float(v) for v in model.coef_[0]]


def probability(margin: np.ndarray, calibration: list[float]) -> np.ndarray:
    return 1 / (1 + np.exp(-(calibration[0] * margin + calibration[1])))


def train_trees(table: data.Table) -> None:
    """The slow part: three tree models, sized on day 7."""
    train, tune = table.days(data.TRAIN), table.days(data.TUNE)
    x, y, x_7, y_7 = table.x[train], table.y[train], table.x[tune], table.y[tune]
    keep = [models.COLUMN[name] for name in NAMES_WITHOUT_PAYMENT_TYPE]
    models.train_xgboost(x, y, x_7, y_7, NAMES).save_model(FOLDER / "xgboost.json")
    models.train_xgboost(x[:, keep], y, x_7[:, keep], y_7, NAMES_WITHOUT_PAYMENT_TYPE).save_model(
        FOLDER / "xgboost_without_payment_type.json"
    )
    models.train_lightgbm(x, y, x_7, y_7, NAMES).save_model(FOLDER / "lightgbm.txt")


def choose(table: data.Table) -> None:
    """Weights come from day 7. The choice, calibration and threshold come from day 8.

    The hybrid is chosen only if its improvement over XGBoost has an interval above zero.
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
    rates = {n: float(y[x[:, c] == 1].mean()) for n, c in models.COLUMN.items() if n[:3] == "is_"}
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
        "two_trees": fit_blend([scores["xgboost"][on_7], scores["lightgbm"][on_7]], y_late[on_7]),
        "hybrid": fit_blend([scores["xgboost"][on_7], scores["gnn"][on_7]], y_late[on_7]),
    }
    scores["two_trees"] = blend([scores["xgboost"], scores["lightgbm"]], weights["two_trees"])
    scores["hybrid"] = blend([scores["xgboost"], scores["gnn"]], weights["hybrid"])

    y_8, groups = y_late[on_8], scheme_groups(ids_late[on_8])
    gains = {
        name: metrics.improvement(y_8, scores[name][on_8], scores["xgboost"][on_8], groups)
        for name in ("hybrid", "two_trees", "gnn", "lightgbm")
    }
    chosen = "hybrid" if gains["hybrid"]["interval"][0] > 0 else "xgboost"
    margin = scores[chosen][on_8]
    platt = LogisticRegression(alpha=1e-6, tol=1e-10).fit(margin[:, None], y_8)
    calibration = [float(platt.coef_[0][0]), float(platt.intercept_[0])]
    choice = {
        "chosen": chosen,
        "weights": weights,
        "calibration": calibration,
        "threshold": float(np.sort(probability(margin, calibration))[-ALERTS_PER_DAY]),
        "alerts_per_day": ALERTS_PER_DAY,
        "payment_type_rates": rates,
        "gain_over_xgboost_day_8": gains,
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
    (FOLDER / "choice.json").write_text(json.dumps(choice, indent=2), encoding="utf-8")
    print(json.dumps(choice, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--choose-only", action="store_true", help="reuse the saved tree models")
    table = data.load_table(period=(1, 8))
    if not parser.parse_args().choose_only:
        train_trees(table)
    choose(table)


if __name__ == "__main__":
    main()
