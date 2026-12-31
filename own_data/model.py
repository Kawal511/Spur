"""Train a risk model on own data, test it once on the newest payments, and store its alerts.

Payments are split by time: the oldest tenth is history only, then come training, tuning, choosing
and the final test. Without enough known laundering there is nothing to learn from, so fixed rules
rank the payments instead.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import numpy as np

from ml import data, metrics, models
from ml.catalog import NAMES
from ml.catalog import explain as describe
from ml.scoring import (
    Reasons,
    blend,
    calibration_table,
    fit_blend,
    fit_calibration,
    probability,
    store_model,
    strongest_reasons,
)
from own_data.settings import DataError, Settings
from spur.cases.grouping import Alert, group_alerts

STARTS = {"train": 0.10, "tune": 0.60, "choose": 0.70, "test": 0.80}
NEEDED = {"train": 30, "tune": 5, "choose": 10, "test": 10}
MOST_ALERTS = 0.05
BANDS = (0.2, 0.4, 0.8, 1.01)
FEWEST_CASES = 10
RULE_POINTS = 7
RULE_FEATURES = (
    "s_new_receivers_24h", "r_new_senders_24h", "s_out_in_ratio_24h", "amount_vs_usual",
    "pair_before",
)  # fmt: skip
GENERAL_REASON = "Several small signs together make this payment unusual"


@dataclass(frozen=True)
class Rows:
    ids: np.ndarray
    minute: np.ndarray
    x: np.ndarray
    y: np.ndarray

    def between(self, first: int, last: int) -> "Rows":
        keep = (self.minute >= first) & (self.minute < last)
        return Rows(self.ids[keep], self.minute[keep], self.x[keep], self.y[keep])

    @property
    def days(self) -> float:
        return max((int(self.minute[-1]) - int(self.minute[0])) / data.MINUTES_PER_DAY, 1.0)


def periods(root: Path) -> tuple[dict[str, tuple[int, int]], dict[str, int]]:
    """Where each period starts and ends, and how much known laundering it holds."""
    with duckdb.connect() as duck:
        found = duck.execute(
            """SELECT f.minute, l.transaction_id IS NOT NULL AS known
               FROM read_parquet(?) f LEFT JOIN read_parquet(?) l USING (transaction_id)
               ORDER BY f.transaction_id""",
            [
                (root / "processed" / "features.parquet").as_posix(),
                (root / "restricted" / data.LABEL_FILE.name).as_posix(),
            ],
        ).fetchnumpy()
    minute, known = found["minute"], found["known"]
    starts = [int(minute[int(len(minute) * share)]) for share in STARTS.values()]
    ends = [*starts[1:], int(minute[-1]) + 1]
    spans = dict(zip(STARTS, zip(starts, ends, strict=True), strict=True))
    laundering = {
        name: int(known[(minute >= first) & (minute < last)].sum())
        for name, (first, last) in spans.items()
    }
    return spans, laundering


def read(root: Path, first: int, last: int) -> Rows:
    return Rows(*data.read_rows(root, first, last - 1))


def alert_total(rows: Rows, per_day: int) -> int:
    """The chosen number per day, but never more than one payment in twenty."""
    return max(1, min(round(per_day * rows.days), int(len(rows.ids) * MOST_ALERTS)))


def past_cases(root: Path, rows: Rows, chance: np.ndarray, threshold: float) -> list[dict]:
    """How many cases with a given score were laundering, in the period used for choosing."""
    alert = chance >= threshold
    with duckdb.connect() as duck:
        source = (root / "processed" / "transactions.parquet").as_posix()
        duck.register("wanted", {"transaction_id": rows.ids[alert]})
        found = duck.execute(
            """SELECT transaction_id, occurred_at, from_account_id, to_account_id
               FROM read_parquet(?) JOIN wanted USING (transaction_id)""",
            [source],
        ).fetchall()
        partners = dict(
            duck.execute(
                """SELECT mine, count(DISTINCT other) FROM (
                       SELECT from_account_id AS mine, to_account_id AS other FROM read_parquet(?)
                       UNION ALL SELECT to_account_id, from_account_id FROM read_parquet(?))
                   WHERE mine <> other GROUP BY mine""",
                [source, source],
            ).fetchall()
        )
    score = dict(zip(rows.ids[alert].tolist(), chance[alert].tolist(), strict=True))
    known = set(rows.ids[rows.y == 1].tolist())
    cases = [
        (max(score[a.alert_id] for a in group), any(a.alert_id in known for a in group))
        for group in group_alerts([Alert(*row) for row in found], partners)
    ]
    result, low = [], 0.0
    for limit in BANDS:
        hits = [hit for highest, hit in cases if low <= highest < limit]
        share = round(100 * sum(hits) / len(hits)) if len(hits) >= FEWEST_CASES else None
        result.append({"below": limit, "cases": len(hits), "percent": share})
        low = limit
    return result


def score_card(rows: Rows, scores: dict[str, np.ndarray], thresholds: dict[str, float]) -> dict:
    return {
        name: {
            "pr_auc": metrics.pr_auc(rows.y, score),
            "at_threshold": metrics.at_threshold(rows.y, score, thresholds[name]),
            "interval": metrics.interval(rows.y, score, thresholds[name], rows.ids, 200),
        }
        for name, score in scores.items()
    }


def learn(settings: Settings, spans: dict[str, tuple[int, int]]) -> tuple[str, dict]:
    """Every choice is made before the test period is scored."""
    root, folder = settings.folder, settings.folder / "models"
    train = read(root, *spans["train"])
    late = read(root, spans["tune"][0], spans["test"][1])
    tune, choose, test = (late.between(*spans[name]) for name in ("tune", "choose", "test"))
    trees = models.train_xgboost(train.x, train.y, tune.x, tune.y, NAMES)
    light = models.train_lightgbm(train.x, train.y, tune.x, tune.y, NAMES)

    def score(rows: Rows) -> dict[str, np.ndarray]:
        return {
            "rules": models.rules_score(rows.x),
            "xgboost": models.score_xgboost(trees, rows.x),
            "lightgbm": models.score_lightgbm(light, rows.x),
        }

    def both(scores: dict[str, np.ndarray]) -> np.ndarray:
        return blend([scores["xgboost"], scores["lightgbm"]], weights)

    on_tune, on_choose = score(tune), score(choose)
    weights = fit_blend([on_tune["xgboost"], on_tune["lightgbm"]], tune.y)
    on_choose["two_trees"] = both(on_choose)
    gain = metrics.improvement(
        choose.y, on_choose["two_trees"], on_choose["xgboost"], choose.ids, 200
    )
    chosen = "two_trees" if gain["interval"][0] > 0 else "xgboost"
    calibration = fit_calibration(on_choose[chosen], choose.y)
    alerts = alert_total(choose, settings.training.alerts_per_day)
    thresholds = {name: float(np.sort(s)[-alerts]) for name, s in on_choose.items()}
    chance = probability(on_choose[chosen], calibration)
    threshold = float(np.sort(chance)[-alerts])
    choice = {
        "chosen": chosen, "weights": weights, "calibration": calibration, "threshold": threshold,
        "alerts_per_day": settings.training.alerts_per_day, "gain_of_both": gain,
    }  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    trees.save_model(folder / "xgboost.json")
    light.save_model(folder / "lightgbm.txt")
    (folder / "choice.json").write_text(json.dumps(choice, indent=2), encoding="utf-8")

    on_test = score(test)
    on_test["two_trees"] = both(on_test)
    test_chance = probability(on_test[chosen], calibration)
    results = {
        "chosen": chosen,
        "measured": True,
        "fresh": {
            "payments": len(test.y),
            "laundering": int(test.y.sum()),
            "models": score_card(test, on_test, thresholds),
            "calibration": calibration_table(test.y, test_chance),
        },
        "past_cases": past_cases(root, choose, chance, threshold),
    }
    ids, scores = np.r_[choose.ids, test.ids], np.r_[chance, test_chance]
    alert = scores >= threshold
    reasons, strength = strongest_reasons(trees, np.r_[choose.x, test.x][alert])
    results["feature_strength"] = strength
    reasons = [r or [{"feature": "model", "value": 1.0, "text": GENERAL_REASON}] for r in reasons]
    version, _ = store_model(
        chosen, threshold, {"features": NAMES} | choice, results,
        [folder / name for name in ("xgboost.json", "lightgbm.txt", "choice.json")],
        ids[alert], scores[alert], reasons,
    )  # fmt: skip
    return version, results | {"alerts": int(alert.sum())}


def rule_reasons(x: np.ndarray) -> Reasons:
    """Name the rules that gave each payment its points."""
    column = models.COLUMN
    result: Reasons = []
    for row in x:
        values = {name: float(np.nan_to_num(row[column[name]])) for name in RULE_FEATURES}
        applies = {
            "s_new_receivers_24h": values["s_new_receivers_24h"] >= 1,
            "r_new_senders_24h": values["r_new_senders_24h"] >= 1,
            "s_out_in_ratio_24h": 0.7 < values["s_out_in_ratio_24h"] < 1.3,
            "amount_vs_usual": values["amount_vs_usual"] > 2,
            "pair_before": values["pair_before"] == 0,
        }
        chosen = [
            {"feature": name, "value": values[name], "text": text}
            for name, yes in applies.items()
            if yes and (text := describe(name, values[name]))
        ]
        result.append(chosen[:3] or [{"feature": "rules", "value": 1.0, "text": GENERAL_REASON}])
    return result


def apply_rules(settings: Settings, spans: dict[str, tuple[int, int]]) -> tuple[str, dict]:
    """Rank the newest payments by hand-written points. The score is not a chance of laundering."""
    rows = read(settings.folder, spans["choose"][0], spans["test"][1])
    points = models.rules_score(rows.x)
    alerts = alert_total(rows, settings.training.alerts_per_day)
    order = np.lexsort((np.random.default_rng(0).random(len(points)), -points))[:alerts]
    order = np.sort(order[points[order] > 0])
    if not len(order):
        raise DataError("No payment shows any warning sign, so there are no alerts")
    score = np.clip(points[order] / RULE_POINTS, 0, 1)
    choice = {
        "chosen": "rules", "threshold": float(score.min()),
        "alerts_per_day": settings.training.alerts_per_day,
    }  # fmt: skip
    folder = settings.folder / "models"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "choice.json").write_text(json.dumps(choice, indent=2), encoding="utf-8")
    results = {"chosen": "rules", "measured": False, "past_cases": []}
    version, _ = store_model(
        "rules", choice["threshold"], choice, results, [folder / "choice.json"],
        rows.ids[order], score, rule_reasons(rows.x[order]),
    )  # fmt: skip
    return version, results | {"alerts": len(order)}


def write_report(settings: Settings, version: str, results: dict) -> Path:
    """Totals only. The report never says which payment was laundering."""
    lines = [f"# {settings.name}: risk model {version}", ""]
    lines += [f"Made on {datetime.now(UTC):%d %B %Y}. Alerts: {results['alerts']:,}.", ""]
    if results["measured"]:
        fresh = results["fresh"]
        lines += [
            f"Tested once on the newest {fresh['payments']:,} payments, of which "
            f"{fresh['laundering']:,} were known laundering. The model never saw them before.",
            "", "| Model | PR-AUC | 95% range | Alerts that were right | Laundering found |",
            "| --- | --- | --- | --- | --- |",
        ]  # fmt: skip
        for name, card in fresh["models"].items():
            low, high = card["interval"]["pr_auc"]
            at = card["at_threshold"]
            used = " (used)" if name == results["chosen"] else ""
            lines.append(
                f"| {name}{used} | {card['pr_auc']:.3f} | {low:.3f} to {high:.3f} | "
                f"{at['precision']:.0%} | {at['recall']:.0%} |"
            )
        lines += [
            "", "PR-AUC is between 0 and 1, and higher is better. Laundering that nobody reported "
            "counts as normal here, so the real numbers can differ.",
        ]  # fmt: skip
    else:
        lines += [
            "There was not enough known laundering to train or test a model, so fixed rules rank "
            "the payments. The score counts warning signs. It is not a chance of laundering.",
        ]
    path = settings.folder / "report.md"
    path.write_text("\n".join([*lines, ""]), encoding="utf-8")
    return path


def train(settings: Settings) -> tuple[str, dict, dict[str, int]]:
    """Return the model version, its results, and the known laundering in each period."""
    spans, laundering = periods(settings.folder)
    enough = all(laundering[name] >= least for name, least in NEEDED.items())
    version, results = (learn if enough else apply_rules)(settings, spans)
    write_report(settings, version, results)
    return version, results, laundering
