import numpy as np
import pytest

from ml import metrics, models
from ml.catalog import NAMES


@pytest.fixture(scope="module")
def sample() -> tuple[np.ndarray, np.ndarray]:
    """Random inputs where laundering depends on two features, with some values missing."""
    rng = np.random.default_rng(5)
    x = rng.random((6000, len(NAMES))).astype(np.float32)
    y = ((x[:, 0] > 0.8) & (x[:, 5] > 0.6)).astype(np.int8)
    x[rng.random(x.shape) < 0.05] = np.nan
    return x, y


def test_training_twice_gives_the_same_model(sample: tuple[np.ndarray, np.ndarray]) -> None:
    x, y = sample
    runs = [
        models.train_xgboost(x[:4000], y[:4000], x[4000:], y[4000:], NAMES, rounds=30)
        for _ in range(2)
    ]
    assert runs[0].save_raw("json") == runs[1].save_raw("json")
    assert metrics.pr_auc(y[4000:], models.score_xgboost(runs[0], x[4000:])) > 0.7


def test_known_precision_and_recall() -> None:
    y = np.array([1, 0, 1, 0, 1])
    score = np.array([0.9, 0.8, 0.7, 0.2, 0.1])
    result = metrics.at_threshold(y, score, 0.7)
    assert (result["alerts"], result["found"]) == (3, 2)
    assert result["precision"] == result["recall"] == pytest.approx(2 / 3)
    assert metrics.at_top(y, score, 1) == {"precision": 1.0, "recall": pytest.approx(1 / 3)}


def test_tied_scores_do_not_reward_row_order() -> None:
    """All scores equal, laundering listed first: the top must look like a random draw."""
    y = np.r_[np.ones(100, int), np.zeros(9900, int)]
    assert metrics.at_top(y, np.zeros(10_000), 1000)["precision"] < 0.03


def test_intervals_surround_the_measured_value() -> None:
    rng = np.random.default_rng(2)
    y = (rng.random(5000) < 0.1).astype(int)
    score = y * 0.5 + rng.random(5000)
    low, high = metrics.interval(y, score, 1.0, np.arange(5000))["pr_auc"]
    assert low < metrics.pr_auc(y, score) < high
    assert metrics.improvement(y, score, score, np.arange(5000))["interval"] == [0.0, 0.0]


def test_rules_ignore_moves_within_one_account(sample: tuple[np.ndarray, np.ndarray]) -> None:
    x = sample[0].copy()
    x[:, models.COLUMN["self_transfer"]] = 1
    assert not models.rules_score(x).any()


def test_intervals_treat_ties_like_the_measured_value() -> None:
    rng = np.random.default_rng(4)
    score = rng.integers(0, 3, 5000).astype(float)
    y = (rng.random(5000) < 0.02 + 0.1 * score).astype(int)
    low, high = metrics.interval(y, score, 2.0, np.arange(5000))["pr_auc"]
    assert low < metrics.pr_auc(y, score) < high


def test_a_payment_type_never_seen_in_training_scores_zero() -> None:
    x = np.zeros((4, len(NAMES)), dtype=np.float32)
    x[:2, models.COLUMN["is_ach"]] = 1
    x[2:, models.COLUMN["is_reinvestment"]] = 1
    score = models.payment_type_score(x, x[:2], np.array([1, 0]))
    assert score.tolist() == [0.5, 0.5, 0.0, 0.0]
