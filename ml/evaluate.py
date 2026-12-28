"""The fresh test on HI-Medium, a repeat on HI-Small days 9 and 10, and the alerts the app uses.

Every choice was made on HI-Small days 1 to 8. HI-Medium was never used for training or choosing, so
its result is the one to quote. HI-Small days 9 and 10 had been seen with an earlier model (D-033).
"""

import hashlib
import json
import pickle
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import lightgbm as lgb
import numpy as np
import xgboost as xgb
from psycopg.types.json import Jsonb
from sklearn.metrics import precision_recall_curve

from ml import data, metrics, models
from ml.catalog import NAMES, NAMES_WITHOUT_PAYMENT_TYPE
from ml.catalog import explain as describe
from ml.train import FOLDER, Scores, add_blends, gnn_scores, probability, scheme_groups
from spur.db.connection import connect

RESULTS = Path("docs/reports/phase2_results.json")
FRESH = Path("data/medium")
EARLIER = FOLDER / "v1" / "fresh_scores.npz"


def score_everything(
    x: np.ndarray, choice: dict, period: tuple[int, int], root: Path
) -> tuple[Scores, dict[str, float]]:
    """Score every payment with each model, and time the ones the app may use."""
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
        "logistic": np.concatenate([logistic.score(part) for part in np.array_split(x, 20)]),
        "xgboost_without_payment_type": models.score_xgboost(blind, x[:, keep]),
    }
    seconds = {}
    for name, score in (
        ("xgboost", lambda: models.score_xgboost(trees, x)),
        ("lightgbm", lambda: models.score_lightgbm(light, x)),
        ("gnn", lambda: gnn_scores(period, root)),
    ):
        started = time.perf_counter()
        scores[name] = score()
        seconds[name] = round(time.perf_counter() - started, 1)
    add_blends(scores, choice["weights"])
    return scores, seconds


def recall_by_scheme(
    ids: np.ndarray, y: np.ndarray, flagged: np.ndarray, root: Path
) -> dict[str, dict]:
    """Share of laundering found, by pattern and by whether the scheme began before the test."""
    with duckdb.connect() as duck:
        rows = duck.execute(
            """SELECT transaction_id, pattern, starts_at < TIMESTAMP '2022-09-09'
               FROM read_parquet(?) JOIN read_parquet(?) USING (scheme_id)""",
            [
                (root / "restricted" / name).as_posix()
                for name in ("scheme_transactions.parquet", "schemes.parquet")
            ],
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
        for name in ("xgboost.json", "lightgbm.txt", "gnn.pt", "choice.json"):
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


def measure(
    table: data.Table, scores: Scores, choice: dict, root: Path, repeats: int
) -> dict[str, object]:
    """Compare every model on one set of days, using thresholds fixed on HI-Small day 8."""
    y, groups = table.y, scheme_groups(table.ids, root)
    chosen = scores[choice["chosen"]]
    chance = probability(chosen, choice["calibration"])
    flagged = chance >= choice["threshold"]

    def score_card(item: tuple[str, np.ndarray]) -> tuple[str, dict]:
        name, score = item
        threshold = choice["margin_thresholds"][name]
        return name, {
            "pr_auc": metrics.pr_auc(y, score),
            "at_threshold": metrics.at_threshold(y, score, threshold),
            "interval": metrics.interval(y, score, threshold, groups, repeats),
        }

    with ThreadPoolExecutor(max_workers=5) as pool:
        by_model = dict(pool.map(score_card, scores.items()))
    curves = {}
    for name in ("logistic", "gnn", "xgboost", choice["chosen"]):
        precision, recall, _ = precision_recall_curve(y, scores[name])
        at = np.linspace(0, 1, 101)
        curves[name] = np.interp(at, recall[::-1], precision[::-1]).round(4).tolist()
    gains = {
        f"over_{other}": metrics.improvement(y, chosen, scores[other], groups, repeats)
        for other in ("xgboost", "lightgbm", "gnn")
    }
    return {
        "payments": len(y),
        "laundering": int(y.sum()),
        "models": by_model,
        "gain_of_chosen": gains,
        "recall": recall_by_scheme(table.ids, y, flagged, root),
        "calibration": calibration_table(y, chance),
        "curves": curves,
    }


def fresh_test(choice: dict) -> dict:
    """The one-time test. The earlier hybrid is compared too if its scores were saved."""
    table = data.load_table(FRESH, data.TEST)
    scores, seconds = score_everything(table.x, choice, data.TEST, FRESH)
    results = measure(table, scores, choice, FRESH, repeats=100)
    results["scoring_seconds"] = seconds
    if EARLIER.exists():
        saved = np.load(EARLIER)
        if not np.array_equal(saved["ids"], table.ids):
            raise ValueError("The earlier scores belong to other payments")
        groups = scheme_groups(table.ids, FRESH)
        old = saved["margin"]
        results["earlier_hybrid"] = {
            "pr_auc": metrics.pr_auc(table.y, old),
            "at_threshold": metrics.at_threshold(table.y, old, float(saved["threshold"])),
            "gain_of_chosen": metrics.improvement(
                table.y, scores[choice["chosen"]], old, groups, 100
            ),
        }
    return results


def main() -> None:
    choice = json.loads((FOLDER / "choice.json").read_text(encoding="utf-8"))
    chosen = choice["chosen"]
    fresh = fresh_test(choice)
    period = (data.TUNE[0], data.TEST[1])
    table = data.load_table(period=period)
    scores, _ = score_everything(table.x, choice, period, data.ROOT)
    test = table.days(data.TEST)
    part = data.Table(table.ids[test], table.day[test], table.x[test], table.y[test])
    repeat = measure(part, {n: s[test] for n, s in scores.items()}, choice, data.ROOT, 300)
    chance = probability(scores[chosen], choice["calibration"])
    alert = chance >= choice["threshold"]
    network = scores["gnn"] >= choice["margin_thresholds"]["gnn"]
    reasons, strength = explain(table.x[alert], None if chosen == "xgboost" else network[alert])
    results = {
        "chosen": chosen,
        "fresh": fresh,
        "seen_before": repeat,
        "feature_strength": strength,
        "alerts": {str(d): int((alert & (table.day == d)).sum()) for d in range(7, 11)},
    }
    unsaved = json.dumps(results, indent=2, allow_nan=False)
    (FOLDER / "evaluation.json").write_text(unsaved, encoding="utf-8")
    version, added = save(choice, results, table.ids[alert], chance[alert], reasons)
    results["model_version"] = version
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(version, "saved" if added else "was already saved; nothing changed")


if __name__ == "__main__":
    main()
