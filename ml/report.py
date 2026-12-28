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
    "hybrid": "XGBoost + GNN", "all_three": "XGBoost + LightGBM + GNN",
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
    fresh, chosen = results["fresh"], results["chosen"]
    models = fresh["models"]
    order = sorted(models, key=lambda name: -models[name]["pr_auc"])
    bars(
        [LABELS[n] for n in order], [models[n]["pr_auc"] for n in order],
        "How well each model ranks laundering, fresh data",
        "PR-AUC, with 95% interval (higher is better)", "phase2_models.png",
        [f"{models[n]['pr_auc']:.3f}" for n in order], {LABELS[chosen]},
        [models[n]["interval"]["pr_auc"] for n in order],
    )  # fmt: skip

    figure, axes = new_figure("Precision against recall, fresh data", 4.6)
    at = [i / 100 for i in range(101)]
    styles = {chosen: (BLUE, "-"), "xgboost": (ORANGE, "--"), "gnn": (AQUA, "-."),
              "logistic": (MUTED, ":")}  # fmt: skip
    for name, (color, line) in styles.items():
        axes.plot(at, fresh["curves"][name], line, color=color, linewidth=2, label=LABELS[name])
    axes.set(xlim=(0, 1), ylim=(0, 1.02))
    axes.set_xlabel("Recall: share of all laundering found", color=MUTED)
    axes.set_ylabel("Precision: share of alerts that are right", color=MUTED)
    axes.grid(color=GRID, linewidth=0.8)
    axes.legend(frameon=False, loc="upper right")
    finish(figure, "phase2_precision_recall.png")

    patterns = fresh["recall"]["pattern"]
    names = sorted(patterns, key=lambda name: -patterns[name]["recall"])
    bars(
        [n.capitalize() for n in names], [patterns[n]["recall"] for n in names],
        "Laundering found, by pattern, fresh data", "Recall at the alert threshold",
        "phase2_patterns.png",
        [f"{patterns[n]['found']:,} of {patterns[n]['laundering']:,}" for n in names],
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


def model_table(models: dict) -> str:
    rows = "\n".join(
        f"| {LABELS[n]} | {m['pr_auc']:.3f} | {percent(m['at_threshold']['precision'])}"
        f" | {percent(m['at_threshold']['recall'])} | {m['at_threshold']['f1']:.3f}"
        f" | {m['at_threshold']['alerts']:,} |"
        for n, m in sorted(models.items(), key=lambda item: -item[1]["pr_auc"])
    )
    return (
        f"| Model | PR-AUC | Precision | Recall | F1 | Alerts |\n|---|---|---|---|---|---|\n{rows}"
    )


def write_report(results: dict, choice: dict) -> None:
    fresh, again, chosen = results["fresh"], results["seen_before"], results["chosen"]
    best, seen = fresh["models"][chosen], again["models"][chosen]
    at, gaps = best["at_threshold"], best["interval"]
    patterns = fresh["recall"]["pattern"]
    listed = [v for name, v in patterns.items() if name != "No listed pattern"]
    found, total = sum(v["found"] for v in listed), sum(v["laundering"] for v in listed)
    hidden = patterns["No listed pattern"]
    bands = "\n".join(
        f"| {percent(b['from'])} to {percent(b['to'])} | {b['payments']:,} | {percent(b['predicted'])}"
        f" | {percent(b['real'])} |"
        for b in fresh["calibration"]
    )
    old = fresh.get("earlier_hybrid")
    earlier = ""
    if old:
        cut = old["at_threshold"]
        earlier = f"""
## Compared with our first hybrid

Both were scored on the same fresh payments.

| Version | PR-AUC | Precision | Recall | F1 | Alerts |
|---|---|---|---|---|---|
| First hybrid (55 features, first GNN) | {old["pr_auc"]:.3f} | {percent(cut["precision"])} | {percent(cut["recall"])} | {cut["f1"]:.3f} | {cut["alerts"]:,} |
| New model | {best["pr_auc"]:.3f} | {percent(at["precision"])} | {percent(at["recall"])} | {at["f1"]:.3f} | {at["alerts"]:,} |

Change in PR-AUC: {gain(old["gain_of_chosen"])}.
"""
    gains = "\n".join(
        f"| {LABELS[name.removeprefix('over_')]} | {gain(value)} |"
        for name, value in fresh["gain_of_chosen"].items()
    )
    speed = ", ".join(f"{LABELS[n]} {s} s" for n, s in fresh["scoring_seconds"].items())
    text = f"""# Phase 2 Report: Risk Model

Model version `{results["model_version"]}`. Generated by `ml/report.py` from stored results. Every approach we tried, and why it was kept or dropped, is in [the experiment log](../experiments.md).

**Synthetic data.** These numbers show how the model works on IBM's simulated payments. They say nothing about real criminals or a real bank.

## Result on fresh data

Chosen model: **{LABELS[chosen]}**. It was trained and chosen on HI-Small days 1 to 8, then tested once on days 9 and 10 of HI-Medium, a separate dataset it had never seen: {fresh["payments"]:,} payments, of which {fresh["laundering"]:,} are laundering.

| Measure | Result | 95% interval |
|---|---|---|
| Precision (alerts that are right) | {percent(at["precision"])} | {span(gaps["precision"])} |
| Recall (laundering found) | {percent(at["recall"])} | {span(gaps["recall"])} |
| F1 | {at["f1"]:.3f} | {gaps["f1"][0]:.3f} to {gaps["f1"][1]:.3f} |
| PR-AUC | {best["pr_auc"]:.3f} | {gaps["pr_auc"][0]:.3f} to {gaps["pr_auc"][1]:.3f} |

It raised {at["alerts"]:,} alerts, of which {at["found"]:,} were laundering, and missed {fresh["laundering"] - at["found"]:,}. Picking payments at random would be right about {percent(fresh["laundering"] / fresh["payments"])} of the time.
{earlier}
## All models on the fresh data

![PR-AUC of every model](phase2_models.png)

{model_table(fresh["models"])}

Each model's threshold gives {choice["alerts_per_day"]} alerts on HI-Small day 8 and was not adjusted for HI-Medium, which has more payments.

![Precision against recall](phase2_precision_recall.png)

| Gain of the chosen model over | Change in PR-AUC |
|---|---|
{gains}

Scoring time: {speed}. This happens in the background, so it adds nothing to page loading.

## What it finds and misses

![Recall by pattern](phase2_patterns.png)

It found {found:,} of {total:,} laundering payments that follow a listed pattern ({percent(found / total)}), but only {hidden["found"]:,} of {hidden["laundering"]:,} that do not ({percent(hidden["recall"])}). The dataset's authors describe the second kind as spending disguised as ordinary activity.

## What drives the alerts

![Strongest features](phase2_features.png)

`s_` is the sender's account, `r_` the receiver's, `so_` the sender's owner and `ro_` the receiver's owner. This covers the XGBoost part only.

## Can the score be read as a chance?

| Score band | Payments | Average score | Really laundering |
|---|---|---|---|
{bands}

## HI-Small days 9 and 10, for reference

These days had already been seen with the first hybrid, so this is not a fresh test.

{model_table(again["models"])}

The chosen model has a PR-AUC of {seen["pr_auc"]:.3f} here. The first hybrid had 0.568 on the same days.

## Limits

- The data is simulated. HI-Medium comes from the same simulator, so it is a test on new payments, not on a new kind of world.
- Payment type is a strong clue that may not exist at a real bank, and a real bank knows only its own customers' owners.
- The period is short, so accounts have little history.
- Intervals treat each laundering scheme as one unit. They do not cover other days or retraining.
"""
    (OUTPUT / "phase2_risk_model.md").write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    choice = json.loads((FOLDER / "choice.json").read_text(encoding="utf-8"))
    draw_charts(results)
    write_report(results, choice)


if __name__ == "__main__":
    main()
