"""The simple baselines and the two tree models."""

import lightgbm as lgb
import numpy as np
import xgboost as xgb
from sklearn.linear_model import LogisticRegression

from ml.catalog import NAMES
from ml.features import FORMATS

SEED = 7
COLUMN = {name: position for position, name in enumerate(NAMES)}
XGB_PARAMS = {
    "objective": "binary:logistic", "eval_metric": "aucpr", "tree_method": "hist",
    "eta": 0.05, "max_depth": 8, "min_child_weight": 10, "subsample": 0.8,
    "colsample_bytree": 0.4, "seed": SEED,
}  # fmt: skip
LGB_PARAMS = {
    "objective": "binary", "metric": "average_precision", "learning_rate": 0.03,
    "num_leaves": 127, "min_data_in_leaf": 100, "bagging_fraction": 0.8, "bagging_freq": 1,
    "feature_fraction": 0.6, "lambda_l2": 5.0, "seed": SEED, "deterministic": True,
    "force_row_wise": True, "verbose": -1,
}  # fmt: skip


def volume_score(x: np.ndarray) -> np.ndarray:
    """Busy accounts first. Uses nothing about how the money moves."""
    return x[:, [COLUMN[n] for n in ("s_out_all", "s_in_all", "r_out_all", "r_in_all")]].sum(1)


def payment_type_score(x: np.ndarray, x_train: np.ndarray, y_train: np.ndarray) -> np.ndarray:
    """The share of laundering seen for this payment type during training."""
    score = np.zeros(len(x))
    for name in FORMATS:
        column = COLUMN[f"is_{name.lower().replace(' ', '_')}"]
        seen = x_train[:, column] == 1
        score[x[:, column] == 1] = y_train[seen].mean() if seen.any() else 0.0
    return score


def rules_score(x: np.ndarray) -> np.ndarray:
    """Points an analyst might give by hand, written before any model was trained.

    Three points at most for many new counterparties, two for quick pass-through, and one each for
    a first payment between the pair and for a larger payment than usual.
    """

    def get(name: str) -> np.ndarray:
        return np.nan_to_num(x[:, COLUMN[name]])

    busiest = np.maximum(get("s_new_receivers_24h"), get("r_new_senders_24h"))
    passing = (get("s_out_in_ratio_24h") > 0.7) & (get("s_out_in_ratio_24h") < 1.3)
    ready = np.nan_to_num(x[:, COLUMN["s_hours_since_in"]], nan=999) < 24
    points = np.minimum(busiest, 3) + 2.0 * (passing & ready)
    points += (x[:, COLUMN["pair_before"]] == 0) + (get("amount_vs_usual") > 2)
    return np.where(x[:, COLUMN["self_transfer"]] == 1, 0, points)


class Logistic:
    """Logistic regression on log-scaled inputs, with missing values marked."""

    def __init__(self) -> None:
        self.model = LogisticRegression(max_iter=600, alpha=0.1, tol=1e-8)
        self.mean = self.std = np.empty(0)

    def _prepare(self, x: np.ndarray) -> np.ndarray:
        filled = np.nan_to_num(x, nan=0.0)
        return np.hstack([np.sign(filled) * np.log1p(np.abs(filled)), np.isnan(x)])

    def fit(self, x: np.ndarray, y: np.ndarray) -> "Logistic":
        """Train on every laundering row and one in ten normal rows, weighted back up."""
        keep = (y == 1) | (np.random.default_rng(SEED).random(len(y)) < 0.1)
        data = self._prepare(x[keep])
        self.mean, self.std = data.mean(0), data.std(0) + 1e-6
        weight = np.where(y[keep] == 1, 1.0, 10.0)
        self.model.fit((data - self.mean) / self.std, y[keep], sample_weight=weight)
        return self

    def score(self, x: np.ndarray) -> np.ndarray:
        return self.model.decision_function((self._prepare(x) - self.mean) / self.std)


def train_xgboost(
    x: np.ndarray, y: np.ndarray, x_tune: np.ndarray, y_tune: np.ndarray,
    names: list[str], changes: dict | None = None, rounds: int = 1500,
) -> xgb.Booster:  # fmt: skip
    """Add trees until the tuning day has not improved for 60 trees, then keep the best size."""
    train = xgb.QuantileDMatrix(x, y, feature_names=names)
    tune = xgb.QuantileDMatrix(x_tune, y_tune, feature_names=names, ref=train)
    booster = xgb.train(
        XGB_PARAMS | (changes or {}), train, rounds, evals=[(tune, "tune")],
        early_stopping_rounds=60, verbose_eval=False,
    )  # fmt: skip
    return booster[: booster.best_iteration + 1]


def score_xgboost(booster: xgb.Booster, x: np.ndarray) -> np.ndarray:
    return booster.inplace_predict(x, predict_type="margin", validate_features=False)


def train_lightgbm(
    x: np.ndarray, y: np.ndarray, x_tune: np.ndarray, y_tune: np.ndarray,
    names: list[str], changes: dict | None = None, rounds: int = 1500,
) -> lgb.Booster:  # fmt: skip
    train = lgb.Dataset(x, y, feature_name=names)
    return lgb.train(
        LGB_PARAMS | (changes or {}), train, rounds, [lgb.Dataset(x_tune, y_tune, reference=train)],
        callbacks=[lgb.early_stopping(60, verbose=False)],
    )  # fmt: skip


def score_lightgbm(booster: lgb.Booster, x: np.ndarray) -> np.ndarray:
    return booster.predict(x, raw_score=True, num_iteration=booster.best_iteration)
