"""Steps shared by the main model and by models trained on own data. None of them needs torch."""

import hashlib
from collections.abc import Iterable
from pathlib import Path

import duckdb
import numpy as np
import xgboost as xgb
from psycopg.types.json import Jsonb
from sklearn.linear_model import LogisticRegression

from ml.catalog import NAMES
from ml.catalog import explain as describe
from spur.db.connection import connect

Reasons = list[list[dict]]


def scheme_groups(ids: np.ndarray, root: Path) -> np.ndarray:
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


def blend(parts: list[np.ndarray], weights: list[float]) -> np.ndarray:
    return sum((w * p for w, p in zip(weights, parts, strict=False)), np.zeros(len(parts[0])))


def fit_blend(parts: list[np.ndarray], y: np.ndarray) -> list[float]:
    model = LogisticRegression(alpha=1e-3, tol=1e-10).fit(np.stack(parts, 1), y)
    return [float(v) for v in model.coef_[0]]


def fit_calibration(margin: np.ndarray, y: np.ndarray) -> list[float]:
    """Turn a model's score into a chance, using payments it was not trained on."""
    platt = LogisticRegression(alpha=1e-6, tol=1e-10).fit(margin[:, None], y)
    return [float(platt.coef_[0][0]), float(platt.intercept_[0])]


def probability(margin: np.ndarray, calibration: list[float]) -> np.ndarray:
    return 1 / (1 + np.exp(-(calibration[0] * margin + calibration[1])))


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


def strongest_reasons(trees: xgb.Booster, x: np.ndarray) -> tuple[Reasons, dict[str, float]]:
    """Give each alert its three strongest reasons, and rank features across all alerts."""
    parts = trees.predict(xgb.DMatrix(x, feature_names=NAMES), pred_contribs=True)[:, :-1]
    reasons: Reasons = []
    for values, effects in zip(x, parts, strict=True):
        chosen: list[dict] = []
        for i in np.argsort(-effects):
            if effects[i] <= 0 or len(chosen) == 3:
                break
            value = float(values[i])
            text = None if np.isnan(value) else describe(NAMES[i], value)
            if text:
                chosen.append({"feature": NAMES[i], "value": value, "text": text})
        reasons.append(chosen)
    strength = dict(zip(NAMES, np.abs(parts).mean(0).round(4).tolist(), strict=True))
    return reasons, dict(sorted(strength.items(), key=lambda item: -item[1]))


def store_model(
    kind: str, threshold: float, settings: dict, metrics: dict, files: Iterable[Path],
    ids: np.ndarray, chance: np.ndarray, reasons: Reasons, db_name: str | None = None,
) -> tuple[str, bool]:  # fmt: skip
    """Store the model and its alerts together. The version name comes from the content."""
    with connect("pipeline", db_name) as conn:
        source = conn.execute(
            "SELECT string_agg(sha256, '' ORDER BY file_name) FROM core.data_loads"
        ).fetchone()[0]
        digest = hashlib.sha256(source.encode())
        for path in files:
            digest.update(path.read_bytes())
        version = f"risk-{digest.hexdigest()[:12]}"
        if conn.execute(
            "SELECT 1 FROM ops.model_versions WHERE model_version = %s", (version,)
        ).fetchone():
            return version, False
        conn.execute(
            """INSERT INTO ops.model_versions
               (model_version, kind, data_sha256, alert_threshold, settings, metrics)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (version, kind, hashlib.sha256(source.encode()).hexdigest(), threshold,
             Jsonb(settings), Jsonb(metrics)),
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
