"""The final test on days 9 and 10, and the alerts for days 7 to 10.

Run this once, after ml.train has fixed every choice. Nothing here may feed back into training.
"""

import hashlib
import json
import pickle
import time
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np
import xgboost as xgb
from psycopg.types.json import Jsonb
from sklearn.metrics import precision_recall_curve

from ml import data, metrics, models
from ml.features import NAMES, NAMES_WITHOUT_PAYMENT_TYPE
from ml.features import explain as describe
from ml.train import FOLDER, SCHEMES, Scores, blend, gnn_scores, probability, scheme_groups
from spur.db.connection import connect

RESULTS = Path("docs/reports/phase2_results.json")
SCHEME_NAMES = Path("data/restricted/schemes.parquet")


def score_everything(x: np.ndarray, choice: dict) -> tuple[Scores, dict[str, float]]:
    """Score every payment from day 7 onwards with each model, and time the ones we may use."""
    keep = [models.COLUMN[name] for name in NAMES_WITHOUT_PAYMENT_TYPE]
    type_score = np.zeros(len(x))
    for name, rate in choice["payment_type_rates"].items():
        type_score[x[:, models.COLUMN[name]] == 1] = rate
    logistic: models.Logistic = pickle.loads((FOLDER / "logistic.pkl").read_bytes())  # noqa: S301
    blind = xgb.Booster(model_file=FOLDER / "xgboost_without_payment_type.json")
    trees = xgb.Booster(model_file=FOLDER / "xgboost.json")
    light = lgb.Booster(model_file=FOLDER / "lightgbm.txt")
    scores: Scores = {
        "volume": models.volume_score(x),
        "payment_type": type_score,
        "rules": models.rules_score(x),
        "logistic": logistic.score(x),
        "xgboost_without_payment_type": models.score_xgboost(blind, x[:, keep]),
        "lightgbm": models.score_lightgbm(light, x),
    }
    started = time.perf_counter()
    scores["xgboost"] = models.score_xgboost(trees, x)
    middle = time.perf_counter()
    scores["gnn"] = gnn_scores((7, 18))
    seconds = {"xgboost": middle - started, "gnn": time.perf_counter() - middle}
    for name, second in (("two_trees", "lightgbm"), ("hybrid", "gnn")):
        scores[name] = blend([scores["xgboost"], scores[second]], choice["weights"][name])
    return scores, seconds


def recall_by_scheme(ids: np.ndarray, y: np.ndarray, flagged: np.ndarray) -> dict[str, dict]:
    """Share of laundering found, by pattern and by whether the scheme began before the test."""
    with duckdb.connect() as duck:
        rows = duck.execute(
            """SELECT transaction_id, pattern, starts_at < TIMESTAMP '2022-09-09'
               FROM read_parquet(?) JOIN read_parquet(?) USING (scheme_id)""",
            [SCHEMES.as_posix(), SCHEME_NAMES.as_posix()],
        ).fetchall()
    known = {number: (pattern, early) for number, pattern, early in rows}
    groups: dict[str, dict[str, list[bool]]] = {"pattern": {}, "began": {}}
    for number, found in zip(ids[y == 1], flagged[y == 1], strict=True):
        pattern, early = known.get(int(number), ("No listed pattern", None))
        groups["pattern"].setdefault(pattern, []).append(bool(found))
        if early is not None:
            when = "Before day 9" if early else "On day 9 or 10"
            groups["began"].setdefault(when, []).append(bool(found))
    return {
        kind: {
            name: {"laundering": len(hits), "found": sum(hits), "recall": sum(hits) / len(hits)}
            for name, hits in sorted(values.items())
        }
        for kind, values in groups.items()
    }


def calibration_table(y: np.ndarray, chance: np.ndarray) -> list[dict[str, float]]:
    """Compare predicted with real shares, in bands wide enough to hold several alerts."""
    edges = [0, 0.001, 0.01, 0.05, 0.2, 0.4, 0.6, 0.8, 1.0001]
    rows = []
    for low, high in zip(edges, edges[1:], strict=False):
        band = (chance >= low) & (chance < high)
        if band.any():
            rows.append({
                "from": low, "to": min(high, 1.0), "payments": int(band.sum()),
                "predicted": float(chance[band].mean()), "real": float(y[band].mean()),
            })  # fmt: skip
    return rows


def explain(x: np.ndarray, network_agrees: np.ndarray | None) -> tuple[list[list[dict]], dict]:
    """Give each alert its three strongest reasons, and rank features across all alerts."""
    trees = xgb.Booster(model_file=FOLDER / "xgboost.json")
    parts = trees.predict(xgb.DMatrix(x, feature_names=NAMES), pred_contribs=True)[:, :-1]
    reasons = []
    for row, (values, effects) in enumerate(zip(x, parts, strict=True)):
        chosen: list[dict] = []
        for i in np.argsort(-effects):
            if effects[i] <= 0 or len(chosen) == 3:
                break
            value = float(values[i])
            text = None if np.isnan(value) else describe(NAMES[i], value)
            if text:
                chosen.append({"feature": NAMES[i], "value": value, "text": text})
        if network_agrees is not None and network_agrees[row]:
            text = "The network model also ranks this payment as high risk"
            chosen.append({"feature": "network_model", "value": 1.0, "text": text})
        reasons.append(chosen)
    strength = dict(zip(NAMES, np.abs(parts).mean(0).round(4).tolist(), strict=True))
    return reasons, dict(sorted(strength.items(), key=lambda item: -item[1]))


def save(
    choice: dict, results: dict, ids: np.ndarray, chance: np.ndarray, reasons: list[list[dict]]
) -> tuple[str, bool]:
    """Store the model and its alerts together. The version name comes from the content."""
    with connect("pipeline") as conn:
        source = conn.execute(
            "SELECT string_agg(sha256, '' ORDER BY file_name) FROM core.data_loads"
        ).fetchone()[0]
        digest = hashlib.sha256(source.encode())
        for name in ("xgboost.json", "gnn.pt", "choice.json"):
            digest.update((FOLDER / name).read_bytes())
        version = f"risk-{digest.hexdigest()[:12]}"
        if conn.execute(
            "SELECT 1 FROM ops.model_versions WHERE model_version = %s", (version,)
        ).fetchone():
            return version, False
        settings = {"features": NAMES, "xgboost": models.XGB_PARAMS} | choice
        conn.execute(
            """INSERT INTO ops.model_versions
               (model_version, kind, data_sha256, alert_threshold, settings, metrics)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (version, choice["chosen"], hashlib.sha256(source.encode()).hexdigest(),
             choice["threshold"], Jsonb(settings), Jsonb(results)),
        )  # fmt: skip
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO ops.alerts (model_version, transaction_id, score, reasons)
                   VALUES (%s, %s, %s, %s)""",
                [
                    (version, int(number), float(score), Jsonb(why))
                    for number, score, why in zip(ids, chance, reasons, strict=True)
                ],
            )
    return version, True


def main() -> None:
    choice = json.loads((FOLDER / "choice.json").read_text(encoding="utf-8"))
    table = data.load_table(period=(7, 18))
    scores, seconds = score_everything(table.x, choice)
    test, day_8 = table.days(data.TEST), table.days(data.CHOOSE)
    y, groups = table.y[test], scheme_groups(table.ids[test])
    per_day = choice["alerts_per_day"]
    by_model = {}
    for name, score in scores.items():
        threshold = float(np.sort(score[day_8])[-per_day])
        by_model[name] = {
            "pr_auc": metrics.pr_auc(y, score[test]),
            "at_threshold": metrics.at_threshold(y, score[test], threshold),
            "top_1000": metrics.at_top(y, score[test], 1000),
            "interval": metrics.interval(y, score[test], threshold, groups),
        }
    chosen = choice["chosen"]
    chance = probability(scores[chosen], choice["calibration"])
    flagged = chance >= choice["threshold"]
    curves = {}
    for name in ("logistic", "gnn", "xgboost", "hybrid"):
        precision, recall, _ = precision_recall_curve(y, scores[name][test])
        at = np.linspace(0, 1, 101)
        curves[name] = np.interp(at, recall[::-1], precision[::-1]).round(4).tolist()
    network = scores["gnn"] >= np.sort(scores["gnn"][day_8])[-per_day]
    raise_alert = flagged & (table.day <= 10)
    reasons, strength = explain(
        table.x[raise_alert], network[raise_alert] if chosen == "hybrid" else None
    )
    with_tail = table.day >= 9
    results = {
        "chosen": chosen,
        "test_payments": int(test.sum()),
        "test_laundering": int(y.sum()),
        "models": by_model,
        "hybrid_gain_over_xgboost": metrics.improvement(
            y, scores["hybrid"][test], scores["xgboost"][test], groups
        ),
        "two_trees_gain_over_xgboost": metrics.improvement(
            y, scores["two_trees"][test], scores["xgboost"][test], groups
        ),
        "recall": recall_by_scheme(table.ids[test], y, flagged[test]),
        "calibration": calibration_table(y, chance[test]),
        "pr_auc_if_late_days_were_included": {
            name: metrics.pr_auc(table.y[with_tail], scores[name][with_tail])
            for name in ("payment_type", "xgboost", "hybrid")
        },
        "curves": curves,
        "feature_strength": strength,
        "scoring_seconds": {k: round(v, 1) for k, v in seconds.items()},
        "scored_payments": len(table.y),
        "alerts": {str(d): int((raise_alert & (table.day == d)).sum()) for d in (7, 8, 9, 10)},
    }
    version, added = save(choice, results, table.ids[raise_alert], chance[raise_alert], reasons)
    results["model_version"] = version
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(version, "saved" if added else "was already saved; nothing changed")


if __name__ == "__main__":
    main()
