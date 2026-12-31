"""The numbers behind the home page and the results page."""

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from spur.api.access import Database, role_needed
from spur.api.cases import READERS, CaseFilter, CaseSummary, RiskWord, Status, rows, summaries
from spur.api.runs import RunSummary, latest_runs
from spur.cases.describe import Pattern

MODELS = {
    "hybrid": "Hybrid", "two_trees": "XGBoost and LightGBM",
    "gnn": "Graph neural network", "xgboost": "XGBoost",
    "lightgbm": "LightGBM", "logistic": "Logistic regression", "rules": "Fixed rules",
}  # fmt: skip
router = APIRouter(tags=["overview"], dependencies=[role_needed(*READERS)])


class Group(BaseModel):
    pattern: Pattern | None
    risk: RiskWord
    cases: int


class Counts(BaseModel):
    days: list[date]
    groups: list[Group]


class Home(BaseModel):
    ready: list[CaseSummary]
    ready_total: int
    statuses: dict[Status, int]
    last_run: RunSummary | None


class ModelResult(BaseModel):
    key: str
    name: str
    pr_auc: float
    precision: float | None
    recall: float | None
    used: bool


class Decisions(BaseModel):
    total: int
    approved: int
    edited: int
    rejected: int


class Results(BaseModel):
    model_version: str | None
    payments: int | None
    laundering: int | None
    models: list[ModelResult]
    decisions: Decisions
    note: str


@router.get("/overview")
def get_home(db: Database) -> Home:
    newest = """c.model_version = (
        SELECT model_version FROM ops.cases ORDER BY case_id DESC LIMIT 1)"""
    statuses = rows(
        db,
        f"SELECT status, count(*) AS n FROM ops.cases c WHERE {newest} GROUP BY status",  # noqa: S608
    )
    counted = {row["status"]: row["n"] for row in statuses}
    ready = summaries(
        db, f"WHERE {newest} AND c.status = 'awaiting_review' ORDER BY c.risk DESC LIMIT 10", {}
    )
    runs = latest_runs(db, 1)
    return Home(
        ready=ready,
        ready_total=counted.get("awaiting_review", 0),
        statuses=counted,
        last_run=runs[0] if runs else None,
    )


@router.get("/counts")
def get_counts(db: Database, chosen: Annotated[CaseFilter, Depends()]) -> Counts:
    """How many cases each pattern and risk has, for what was typed or chosen."""
    where, values = chosen.where()
    source = f"FROM ops.cases c LEFT JOIN ops.case_facts f USING (case_id) WHERE {where}"
    groups = rows(
        db,
        f"""SELECT f.pattern, CASE WHEN c.risk >= 0.8 THEN 'high' WHEN c.risk >= 0.4
                THEN 'medium' ELSE 'low' END AS risk, count(*) AS cases
            {source} GROUP BY 1, 2""",  # noqa: S608
        values,
    )
    days = rows(
        db,
        """SELECT DISTINCT last_alert_at::date AS day FROM ops.cases WHERE model_version = (
               SELECT model_version FROM ops.cases ORDER BY case_id DESC LIMIT 1) ORDER BY day""",
    )
    return Counts(days=[row["day"] for row in days], groups=[Group(**row) for row in groups])


@router.get("/results")
def get_results(db: Database) -> Results:
    """Stored totals only. Nothing here says which payment or case was laundering."""
    model = rows(
        db,
        """SELECT model_version, metrics->'fresh' AS fresh, kind,
               (SELECT coalesce(bool_or(synthetic), false) FROM core.data_loads) AS synthetic
           FROM ops.model_versions
           ORDER BY created_at DESC LIMIT 1""",
    )
    fresh: dict[str, Any] = (model[0]["fresh"] if model else None) or {}
    scores = fresh.get("models", {})
    decided = rows(
        db,
        """SELECT count(*) AS total, count(*) FILTER (WHERE action = 'approve') AS approved,
               count(*) FILTER (WHERE action = 'edit') AS edited,
               count(*) FILTER (WHERE action = 'reject') AS rejected FROM ops.decisions""",
    )[0]
    kind = model[0]["kind"] if model else None
    payments = "synthetic payments" if model and model[0]["synthetic"] else "payments"
    note = f"Measured on {payments} that the models had never seen before."
    if kind == "rules":
        note = "There was too little known laundering to train a model, so fixed rules are used."
    return Results(
        model_version=model[0]["model_version"] if model else None,
        payments=fresh.get("payments"),
        laundering=fresh.get("laundering"),
        models=[
            ModelResult(
                key=key, name=name, pr_auc=scores[key]["pr_auc"],
                precision=scores[key].get("at_threshold", {}).get("precision"),
                recall=scores[key].get("at_threshold", {}).get("recall"),
                used=key == kind,
            )
            for key, name in MODELS.items() if key in scores
        ],
        decisions=Decisions(**decided),
        note=note,
    )  # fmt: skip
