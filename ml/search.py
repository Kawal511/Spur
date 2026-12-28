"""Compare settings for the tree models. Every choice uses day 7 only.

The winners are the defaults in ml.models.
"""

import json
import time
from pathlib import Path

from ml import data, metrics, models
from ml.features import NAMES

XGB_START = {"eta": 0.1, "colsample_bytree": 0.6}
LGB_START = {"learning_rate": 0.05}
XGB_TRIALS = [
    {},
    {"max_depth": 6},
    {"max_depth": 10, "min_child_weight": 20},
    {"scale_pos_weight": 10},
    {"eta": 0.05, "colsample_bytree": 0.4},
]
LGB_TRIALS = [{}, {"num_leaves": 63}, {"scale_pos_weight": 10}, {"learning_rate": 0.03}]


def main(output: Path = Path("data/models/search.json")) -> None:
    table = data.load_table(period=(1, 7))
    train, tune = table.days(data.TRAIN), table.days(data.TUNE)
    parts = (table.x[train], table.y[train], table.x[tune], table.y[tune])
    del table
    results = []
    for name, start, trials, fit, score in (
        ("xgboost", XGB_START, XGB_TRIALS, models.train_xgboost, models.score_xgboost),
        ("lightgbm", LGB_START, LGB_TRIALS, models.train_lightgbm, models.score_lightgbm),
    ):
        for changes in trials:
            started = time.perf_counter()
            model = fit(*parts, NAMES, start | changes)
            result = {
                "model": name,
                "changes": changes,
                "day_7_pr_auc": metrics.pr_auc(parts[3], score(model, parts[2])),
                "seconds": round(time.perf_counter() - started),
            }
            results.append(result)
            print(result, flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
