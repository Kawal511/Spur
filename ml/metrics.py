"""Scores for rare events. Accuracy is left out on purpose; see decision D-015."""

import numpy as np
from sklearn.metrics import average_precision_score


def at_top(y: np.ndarray, score: np.ndarray, k: int) -> dict[str, float]:
    """Precision and recall if only the k highest scores were checked. Ties are drawn at random."""
    tie_break = np.random.default_rng(0).random(len(y))
    top = np.lexsort((tie_break, -score))[:k]
    found = int(y[top].sum())
    return {"precision": found / k, "recall": found / max(int(y.sum()), 1)}


def at_threshold(y: np.ndarray, score: np.ndarray, threshold: float) -> dict[str, float]:
    flagged = score >= threshold
    found = int(y[flagged].sum())
    precision = found / max(int(flagged.sum()), 1)
    recall = found / max(int(y.sum()), 1)
    f1 = 2 * precision * recall / (precision + recall) if found else 0.0
    return {"alerts": int(flagged.sum()), "found": found} | {
        "precision": precision, "recall": recall, "f1": f1,
    }  # fmt: skip


def pr_auc(y: np.ndarray, score: np.ndarray) -> float:
    return float(average_precision_score(y, score))


def weighted_pr_auc(ends: np.ndarray, hit: np.ndarray, weight: np.ndarray) -> float:
    """PR-AUC for sorted, weighted rows. Tied scores count as one step, as in scikit-learn."""
    true = np.cumsum(weight * hit)[ends]
    total = np.cumsum(weight)[ends]
    gained = np.diff(true, prepend=0.0)
    return float((gained * true / np.maximum(total, 1)).sum() / max(true[-1], 1))


def last_of_ties(sorted_score: np.ndarray) -> np.ndarray:
    return np.r_[np.flatnonzero(np.diff(sorted_score)), len(sorted_score) - 1]


def interval(
    y: np.ndarray, score: np.ndarray, threshold: float, groups: np.ndarray, repeats: int = 300
) -> dict[str, list[float]]:
    """95% bootstrap intervals that resample whole groups.

    Transactions from one laundering scheme are alike, so each scheme is drawn as a unit.
    """
    rng = np.random.default_rng(0)
    _, group = np.unique(groups, return_inverse=True)
    order = np.argsort(-score, kind="stable")
    group, hit, flagged = group[order], y[order].astype(float), score[order] >= threshold
    ends = last_of_ties(score[order])
    results = []
    for _ in range(repeats):
        weight = rng.poisson(1.0, group.max() + 1)[group].astype(float)
        total = max((weight * hit).sum(), 1)
        found = (weight * hit * flagged).sum()
        p, r = found / max((weight * flagged).sum(), 1), found / total
        results.append([weighted_pr_auc(ends, hit, weight), p, r, 2 * p * r / max(p + r, 1e-9)])
    low, high = np.percentile(results, [2.5, 97.5], axis=0)
    names = ("pr_auc", "precision", "recall", "f1")
    return {n: [float(a), float(b)] for n, a, b in zip(names, low, high, strict=True)}


def improvement(
    y: np.ndarray, new: np.ndarray, old: np.ndarray, groups: np.ndarray, repeats: int = 300
) -> dict[str, float | list[float]]:
    """How much PR-AUC changes, with a 95% interval from the same resamples for both scores."""
    rng = np.random.default_rng(1)
    _, group = np.unique(groups, return_inverse=True)
    orders = [np.argsort(-score, kind="stable") for score in (new, old)]
    ends = [last_of_ties(s[o]) for s, o in zip((new, old), orders, strict=True)]
    changes = []
    for _ in range(repeats):
        weight = rng.poisson(1.0, group.max() + 1)[group].astype(float)
        values = [
            weighted_pr_auc(end, y[order].astype(float), weight[order])
            for end, order in zip(ends, orders, strict=True)
        ]
        changes.append(values[0] - values[1])
    low, high = np.percentile(changes, [2.5, 97.5])
    return {"change": pr_auc(y, new) - pr_auc(y, old), "interval": [float(low), float(high)]}
