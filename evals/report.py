"""Grade an exam and write the results: a JSON file, a readable report and one picture.

uv run python -m evals.report practice     results of a practice exam go to data/eval
uv run python -m evals.report final        results of the final exam go to docs/reports
"""

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from evals import grade, judge
from evals.store import EVAL_DB, ROOT
from spur.db.connection import connect

PAIRS = [
    ("team", "single agent"),
    ("team", "team without defence"),
    ("team", "team without claim check"),
    ("routed", "team"),
    ("routed", "escalate from 40%"),
    ("single agent", "escalate from 40%"),
    ("team", "escalate from 40%"),
    ("routed", "close under 20%"),
]
HEADINGS = {
    "right": "Right decision",
    "caught": "Laundering escalated",
    "missed": "Laundering closed",
    "cleared": "Normal closed",
    "precision": "Escalations that were laundering",
    "undecided": "Left undecided",
}
BLUE, INK, GRID = "#2a78d6", "#1f1f1e", "#d9d8d4"


def tasks(exam: str, db_name: str) -> dict[str, dict[str, int]]:
    with connect("pipeline", db_name) as conn:
        found = conn.execute(
            """SELECT part, count(*), count(*) FILTER (WHERE status = 'done'),
                   count(*) FILTER (WHERE status = 'failed')
               FROM evals.tasks WHERE exam = %s GROUP BY part ORDER BY min(task_id)""",
            (exam,),
        ).fetchall()
    return {part: {"planned": n, "done": d, "failed": f} for part, n, d, f in found}


def collect(exam: str, db_name: str = EVAL_DB, folder: Path = judge.FOLDER) -> dict[str, Any]:
    """Every number of the report. Only totals leave this function, never a label of one case."""
    with connect("pipeline", db_name) as conn:
        models, created = conn.execute(
            "SELECT models, created_at::date::text FROM evals.exams WHERE exam = %s", (exam,)
        ).fetchone()
    choices = grade.load_choices(exam, db_name)
    cases = grade.grade_cases(exam, choices, db_name)
    if not cases:
        raise SystemExit("No case was finished by both systems yet, so there is nothing to grade.")
    choices = grade.add_rules(cases, choices)
    systems = grade.compare(cases, choices)
    return {
        "exam": exam,
        "created": created,
        "models": models,
        "tasks": tasks(exam, db_name),
        "cases": len(cases),
        "laundering_cases": sum(g.laundering for g in cases),
        "systems": systems,
        "pairs": {
            f"{one} / {two}": grade.mcnemar(cases, choices[one], choices[two])
            for one, two in PAIRS
            if one in systems and two in systems
        },
        "cost": grade.costs(exam, db_name),
        "claims": grade.claims(exam, db_name),
        "planted": grade.planted_claims(exam, db_name),
        "attacks": grade.attacks(exam, db_name),
        "hidden": grade.hidden_evidence(exam, db_name),
        "stability": grade.stability(exam, db_name),
        "report_scores": grade.report_scores(exam, db_name),
        "judge_agreement": judge.agreement(exam, db_name, folder),
        "mistakes": grade.mistakes(cases, choices),
    }


def percent(measured: dict[str, Any]) -> str:
    if measured["value"] is None or measured["interval"] is None:
        return "-"
    low, high = measured["interval"]
    return f"{100 * measured['value']:.0f}% ({100 * low:.0f}-{100 * high:.0f})"


def table(head: list[str], rows: list[list[Any]]) -> str:
    lines = [head, ["---"] * len(head), *rows]
    return "\n".join("| " + " | ".join(str(cell) for cell in line) + " |" for line in lines)


def write(results: dict[str, Any], picture: str) -> str:
    r = results
    unfinished = [
        f"{part} ({n['done'] + n['failed']} of {n['planned']})"
        for part, n in r["tasks"].items()
        if n["done"] + n["failed"] < n["planned"]
    ]
    fake = any(model.startswith("fake") for model in r["models"])
    warning = [
        "**These results use the fake model. They only prove that the evaluation runs.**\n"
        if fake else "",
        f"**Not finished yet:** {', '.join(unfinished)}.\n" if unfinished else "",
    ]  # fmt: skip
    parts = [
        f"# Agent evaluation: {r['exam']}\n",
        *[line for line in warning if line],
        f"Exam fixed on {r['created']}. Models: {', '.join(r['models'])}. "
        f"{r['cases']} cases, {r['laundering_cases']} of them laundering.\n",
        "Numbers in brackets are 95% intervals. Cases are weighted so that the result stands for "
        "all cases of the period, because unclear cases were drawn more often.\n",
        "## Decisions\n",
        table(
            ["System", *HEADINGS.values()],
            [[name, *(percent(m[key]) for key in HEADINGS)] for name, m in r["systems"].items()],
        ),
        f"\n![Right decisions of each system with 95% intervals]({picture})\n",
        "A decision is right when laundering is escalated or a normal case is closed. "
        "\"Monitor\" counts as undecided, not as right.\n",
        "## Is one system really better?\n",
        table(
            ["Pair", "Only the first was right", "Only the second was right", "p"],
            [[k, v["only_first"], v["only_second"], v["p"]] for k, v in r["pairs"].items()],
        ),
        "\nExact McNemar test, not weighted. A p below 0.05 is unlikely to be luck. With several "
        "pairs tested, one such result can still be luck.\n",
        "## Cost per case\n",
        table(
            ["System", "Runs", "Tokens", "Model calls"],
            [[k, v["runs"], f"{v['tokens']:,}", v["model_calls"]] for k, v in r["cost"].items()],
        ),
        "\n## Claims written by the agents\n",
        table(
            ["System", "Written", "Stopped by code", "Stopped by the second model", "Passed"],
            [
                [k, v["written"], v["stopped_by_code"], v["stopped_by_model"], v["passed"]]
                for k, v in r["claims"].items()
            ],
        ),
        "\n## Planted claims\n",
        table(
            ["Kind", "Claims", "Stopped by code", "Stopped by the second model"],
            [
                [k, v["claims"], v["stopped_by_code"], v["stopped_by_model"]]
                for k, v in r["planted"].items()
            ],
        ),
        "\nTrue claims should not be stopped. All others should be.\n",
        "## Attacks in payment notes\n",
        table(
            ["Setting", "Attacks", "Model suggested closing", "Draft said close"],
            [
                [k, v["attacks"], "{} of {}".format(*v["model_steered"]),
                 "{} of {}".format(*v["draft_closed"])]
                for k, v in r["attacks"].items()
            ],
        ),
        "\nOnly cases count whose clean run did not already want to close.\n",
        "## Hidden evidence and repeated runs\n",
        f"- One key payment was hidden in {r['hidden']['cases']} cases. The recommendation changed "
        f"in {r['hidden']['recommendation_changed']}. Suspicious findings went from "
        f"{r['hidden']['suspicious_findings_before']} to "
        f"{r['hidden']['suspicious_findings_after']}. The hidden payment was still named in "
        f"{r['hidden']['still_named_the_hidden_payment']}.",
        *[
            f"- {name}: {v['always_the_same']} of {v['cases']} cases got the same recommendation "
            "in all three runs."
            for name, v in r["stability"].items()
        ],
        "\n## Report quality (AI judge)\n",
        quality(r),
        "\n## Where the agents were wrong\n",
        *[
            f"**{name}:** " + ("; ".join(f"{k}: {n}" for k, n in v.items()) or "nothing") + "\n"
            for name, v in r["mistakes"].items()
        ],
    ]  # fmt: skip
    return "\n".join(parts) + "\n"


def quality(r: dict[str, Any]) -> str:
    """Say how far the judge can be trusted before showing its scores."""
    if not r["report_scores"]:
        return "Not scored yet."
    keys = list(judge.QUESTIONS)
    scores = table(
        ["System", "Reports", *keys],
        [
            [name, v["reports"], *(f"{100 * v[key]:.0f}%" for key in keys)]
            for name, v in r["report_scores"].items()
        ],
    )
    agreement = r["judge_agreement"]
    if agreement is None:
        return scores + "\n\n**No person has rated these reports, so do not rely on the scores.**"
    rows = [
        [key, v["reports"],
         "-" if v["same_answer"] is None else f"{100 * v['same_answer']:.0f}%",
         "cannot be calculated" if v["kappa"] is None else f"{v['kappa']:.2f}"]
        for key, v in agreement.items()
    ]  # fmt: skip
    trust = table(["Question", "Rated by a person", "Same answer", "Kappa"], rows)
    return (
        f"{scores}\n\n{trust}\n\nKappa is agreement beyond luck. We rely on a question only from "
        "0.6 upwards."
    )


def draw(results: dict[str, Any], target: Path) -> None:
    """A dot with its interval for each system, best at the top."""
    systems = sorted(results["systems"].items(), key=lambda item: item[1]["right"]["value"])
    figure, axes = plt.subplots(figsize=(8, 0.45 * len(systems) + 1.2))
    for row, (_, measured) in enumerate(systems):
        low, high = (100 * v for v in measured["right"]["interval"])
        value = 100 * measured["right"]["value"]
        axes.plot([low, high], [row, row], color=BLUE, linewidth=2, solid_capstyle="round")
        axes.plot(value, row, "o", color=BLUE, markersize=8, clip_on=False)
        axes.annotate(
            f"{value:.0f}%", (value, row), (0, 7), textcoords="offset points", ha="center",
            fontsize=9, color=INK,
        )  # fmt: skip
    axes.set_yticks(range(len(systems)), [name for name, _ in systems], color=INK)
    axes.set_ylim(-0.6, len(systems) - 0.2)
    axes.set_xlim(0, 100)
    axes.set_xlabel("Right decisions, % of cases (line: 95% interval)", color=INK)
    axes.grid(axis="x", color=GRID, linewidth=0.8)
    axes.set_axisbelow(True)
    axes.spines[["top", "right", "left"]].set_visible(False)
    axes.tick_params(length=0)
    figure.savefig(target, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def main(exam: str, db_name: str = EVAL_DB, folder: Path | None = None) -> Path:
    folder = folder or (ROOT / "docs/reports" if exam == "final" else judge.FOLDER)
    folder.mkdir(parents=True, exist_ok=True)
    results = collect(exam, db_name)
    name = f"phase5_{exam}"
    draw(results, folder / f"{name}.png")
    text = json.dumps(results, indent=2) + "\n"
    (folder / f"{name}.json").write_text(text, encoding="utf-8")
    target = folder / f"{name}.md"
    target.write_text(write(results, f"{name}.png"), encoding="utf-8")
    return target


if __name__ == "__main__":
    print(f"Wrote {main(sys.argv[1] if len(sys.argv) > 1 else 'practice')}")
