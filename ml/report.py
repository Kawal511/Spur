"""Turn the stored test results into charts and a readable report. Computes no new scores."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ml.evaluate import RESULTS
from ml.train import FOLDER

OUTPUT = Path("docs/reports")
INK, MUTED, GRID, QUIET = "#191919", "#666666", "#e6e6e6", "#b8bec6"
BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
LABELS = {
    "volume": "Payment volume only", "payment_type": "Payment type only",
    "rules": "Hand-written rules", "logistic": "Logistic regression",
    "xgboost_without_payment_type": "XGBoost without payment type", "gnn": "GNN alone",
    "lightgbm": "LightGBM", "xgboost": "XGBoost", "two_trees": "XGBoost + LightGBM",
    "hybrid": "Hybrid (XGBoost + GNN)",
}  # fmt: skip


def new_figure(title: str, height: float) -> tuple[plt.Figure, plt.Axes]:
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "text.color": INK})
    figure, axes = plt.subplots(figsize=(8, height), dpi=150)
    axes.set_title(title, loc="left", fontsize=12, fontweight="bold", pad=14)
    axes.spines[["top", "right", "left"]].set_visible(False)
    axes.spines["bottom"].set_color(GRID)
    axes.tick_params(colors=MUTED, length=0)
    axes.set_axisbelow(True)
    return figure, axes


def finish(figure: plt.Figure, name: str) -> None:
    figure.tight_layout()
    figure.savefig(OUTPUT / name)
    plt.close(figure)


def bars(
    names: list[str], values: list[float], title: str, axis: str, file: str,
    notes: list[str], strong: set[str], errors: list[list[float]] | None = None,
) -> None:  # fmt: skip
    """Horizontal bars, first name at the top, each with its value written beside it."""
    figure, axes = new_figure(title, 1.4 + 0.38 * len(names))
    rows = range(len(names))[::-1]
    axes.barh(rows, values, height=0.62, color=[BLUE if n in strong else QUIET for n in names])
    ends = values
    if errors:
        for row, (low, high) in zip(rows, errors, strict=True):
            axes.plot([low, high], [row, row], color=INK, linewidth=1.2)
        ends = [high for _, high in errors]
    for row, end, note in zip(rows, ends, notes, strict=True):
        axes.text(end + max(ends) * 0.012, row, note, va="center", fontsize=9)
    axes.set_yticks(list(rows), names, color=INK)
    axes.set_xlim(0, max(ends) * 1.14)
    axes.set_xlabel(axis, color=MUTED)
    axes.xaxis.grid(color=GRID, linewidth=0.8)
    finish(figure, file)


def draw_charts(results: dict) -> None:
    models = results["models"]
    order = sorted(LABELS, key=lambda name: -models[name]["pr_auc"])
    bars(
        [LABELS[n] for n in order], [models[n]["pr_auc"] for n in order],
        "How well each model ranks laundering, days 9 and 10",
        "PR-AUC, with 95% interval (higher is better)", "phase2_models.png",
        [f"{models[n]['pr_auc']:.3f}" for n in order], {LABELS[results["chosen"]]},
        [models[n]["interval"]["pr_auc"] for n in order],
    )  # fmt: skip

    figure, axes = new_figure("Precision against recall, days 9 and 10", 4.6)
    at = [i / 100 for i in range(101)]
    styles = {"hybrid": (BLUE, "-"), "xgboost": (ORANGE, "--"), "gnn": (AQUA, "-."),
              "logistic": (MUTED, ":")}  # fmt: skip
    for name, (color, line) in styles.items():
        axes.plot(at, results["curves"][name], line, color=color, linewidth=2, label=LABELS[name])
    axes.set(xlim=(0, 1), ylim=(0, 1.02))
    axes.set_xlabel("Recall: share of all laundering found", color=MUTED)
    axes.set_ylabel("Precision: share of alerts that are right", color=MUTED)
    axes.grid(color=GRID, linewidth=0.8)
    axes.legend(frameon=False, loc="upper right")
    finish(figure, "phase2_precision_recall.png")

    patterns = results["recall"]["pattern"]
    names = sorted(patterns, key=lambda name: -patterns[name]["recall"])
    bars(
        [n.capitalize() for n in names], [patterns[n]["recall"] for n in names],
        "Laundering found, by pattern", "Recall at the alert threshold", "phase2_patterns.png",
        [f"{patterns[n]['found']} of {patterns[n]['laundering']}" for n in names],
        {n.capitalize() for n in names},
    )  # fmt: skip

    strength = dict(list(results["feature_strength"].items())[:12])
    bars(
        list(strength), list(strength.values()), "What drives the alerts most",
        "Average effect on the XGBoost score", "phase2_features.png",
        [f"{v:.2f}" for v in strength.values()], set(strength),
    )  # fmt: skip


def percent(value: float) -> str:
    return f"{value * 100:.1f}%"


def span(pair: list[float]) -> str:
    return f"{pair[0] * 100:.1f} to {pair[1] * 100:.1f}%"


def gain(entry: dict) -> str:
    low, high = entry["interval"]
    return f"{entry['change']:+.3f} (95% interval {low:+.3f} to {high:+.3f})"


def write_report(results: dict, choice: dict) -> None:
    models, best = results["models"], results["models"][results["chosen"]]
    order = sorted(LABELS, key=lambda name: -models[name]["pr_auc"])
    rows = "\n".join(
        f"| {LABELS[n]} | {models[n]['pr_auc']:.3f} | {percent(models[n]['at_threshold']['precision'])}"
        f" | {percent(models[n]['at_threshold']['recall'])} | {models[n]['at_threshold']['f1']:.3f}"
        f" | {models[n]['at_threshold']['alerts']:,} |"
        for n in order
    )
    bands = "\n".join(
        f"| {percent(b['from'])} to {percent(b['to'])} | {b['payments']:,} | {percent(b['predicted'])}"
        f" | {percent(b['real'])} |"
        for b in results["calibration"]
    )
    began = "\n".join(
        f"| {name} | {v['laundering']} | {percent(v['recall'])} |"
        for name, v in results["recall"]["began"].items()
    )
    late = results["pr_auc_if_late_days_were_included"]
    late_rows = "\n".join(
        f"| {LABELS[n]} | {models[n]['pr_auc']:.3f} | {late[n]:.3f} |" for n in late
    )
    at, gaps = best["at_threshold"], best["interval"]
    day_8 = choice["gain_over_xgboost_day_8"]
    text = f"""# Phase 2 Report: Risk Model

Model version `{results["model_version"]}`. Generated by `ml/report.py` from stored results.

**Synthetic data.** These numbers show how the model works on IBM's simulated payments. They say nothing about real criminals or a real bank.

## Result

Chosen model: **{LABELS[results["chosen"]]}**. It was tested once on days 9 and 10, which played no part in training or in any choice: {results["test_payments"]:,} payments, of which {results["test_laundering"]} are laundering.

| Measure | Result | 95% interval |
|---|---|---|
| Precision (alerts that are right) | {percent(at["precision"])} | {span(gaps["precision"])} |
| Recall (laundering found) | {percent(at["recall"])} | {span(gaps["recall"])} |
| F1 | {at["f1"]:.3f} | {gaps["f1"][0]:.3f} to {gaps["f1"][1]:.3f} |
| PR-AUC | {best["pr_auc"]:.3f} | {gaps["pr_auc"][0]:.3f} to {gaps["pr_auc"][1]:.3f} |

It raised {at["alerts"]:,} alerts, of which {at["found"]} were laundering. **It missed {results["test_laundering"] - at["found"]}.** Picking payments at random would be right about {percent(results["test_laundering"] / results["test_payments"])} of the time.

## All models

![PR-AUC of every model](phase2_models.png)

| Model | PR-AUC | Precision | Recall | F1 | Alerts |
|---|---|---|---|---|---|
{rows}

Each model's threshold gives {choice["alerts_per_day"]} alerts on day 8. Models with many tied scores can raise far more.

![Precision against recall](phase2_precision_recall.png)

## Did the GNN help?

The rule was fixed before the results were seen: choose the hybrid only if its gain over XGBoost on day 8 has an interval above zero.

| Change in PR-AUC against XGBoost | Day 8 (used to choose) | Days 9 and 10 (test) |
|---|---|---|
| Adding the GNN | {gain(day_8["hybrid"])} | {gain(results["hybrid_gain_over_xgboost"])} |
| Adding LightGBM (control) | {gain(day_8["two_trees"])} | {gain(results["two_trees_gain_over_xgboost"])} |

The control shows how much comes from simply combining any two models.

Scoring {results["scored_payments"]:,} payments took {results["scoring_seconds"]["xgboost"]} s for XGBoost and {results["scoring_seconds"]["gnn"]} s for the GNN, which includes loading the network. This happens in the background, so it adds nothing to page loading.

## What it finds and misses

![Recall by pattern](phase2_patterns.png)

| Scheme began | Laundering payments | Recall |
|---|---|---|
{began}

## What drives the alerts

![Strongest features](phase2_features.png)

`s_` is the sender's account and `r_` is the receiver's.

## Can the score be read as a chance?

| Score band | Payments | Average score | Really laundering |
|---|---|---|---|
{bands}

## Effect of the misleading late days

| PR-AUC | Days 9 and 10 | If days 11 to 18 were included |
|---|---|---|
{late_rows}

## Limits

- The data is simulated, and payment type is a strong clue that may not exist at a real bank.
- The period is short, so accounts have little history.
- The results cannot be compared directly with published ones, because the late days are excluded.
- Intervals treat each laundering scheme as one unit. They do not cover other days, other datasets or retraining with another random seed.
"""
    (OUTPUT / "phase2_risk_model.md").write_text(text, encoding="utf-8")


def main() -> None:
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    choice = json.loads((FOLDER / "choice.json").read_text(encoding="utf-8"))
    draw_charts(results)
    write_report(results, choice)


if __name__ == "__main__":
    main()
