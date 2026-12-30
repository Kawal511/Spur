"""What the agents did: every step, tool, model and claim of a run, as it was recorded."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from spur.agents.router import System
from spur.api.access import Database, role_needed
from spur.api.cases import READERS, CaseId, FindingView, find_case, rows
from spur.cases.workflow import Outcome

RunStatus = Literal["queued", "running", "awaiting_review", "completed", "failed"]
NOT_A_STEP = ("case answers",)
TEXTS = {
    "case_overview": "Reading the flagged payments of the case",
    "account_history": "Comparing {who} before and after the first alert",
    "list_payments": "Reading the payments of {who}",
    "money_trail": "Following the money of {who}",
    "find_patterns": "Looking for known patterns",
    "find_relays": "Looking for money that was passed on",
    "customer_profile": "Reading the customer record of {who}",
    "check_watchlist": "Comparing the owners with the watchlist",
}
router = APIRouter(tags=["runs"], dependencies=[role_needed(*READERS)])


class Step(BaseModel):
    event_id: int
    step: str
    message: str
    questions: dict[str, str]
    happened_at: datetime


class ToolUse(BaseModel):
    number: int
    agent: str
    tool: str
    text: str
    called_at: datetime


class ModelUse(BaseModel):
    agent: str
    provider: str
    model: str
    cached: bool
    input_tokens: int
    output_tokens: int
    milliseconds: int
    called_at: datetime


class RunSummary(BaseModel):
    run_id: UUID
    case_id: int
    name: str | None
    system: System
    status: RunStatus
    created_at: datetime
    started_at: datetime | None
    seconds: float | None
    claims: int
    passed: int
    recommendation: Outcome | None


class RunView(RunSummary):
    steps: list[Step]
    tools: list[ToolUse]
    models: list[ModelUse]
    findings: list[FindingView]
    summary: str | None
    waiting: str | None = Field(description="Why the run stands still, if it does")


RUNS = """
SELECT r.run_id, r.case_id, f.name, r.system, r.status, r.created_at, r.started_at,
    extract(epoch FROM (SELECT max(happened_at) FROM ops.audit_events e
        WHERE e.run_id = r.run_id AND e.kind = 'agent_step') - r.started_at)::float8 AS seconds,
    (SELECT count(*) FROM ops.findings n WHERE n.run_id = r.run_id) AS claims,
    (SELECT count(*) FROM ops.findings n WHERE n.run_id = r.run_id AND n.verified) AS passed,
    draft.recommendation, draft.summary
FROM ops.agent_runs r
LEFT JOIN ops.case_facts f USING (case_id)
LEFT JOIN ops.reports draft ON draft.run_id = r.run_id AND draft.version = 1
"""


def latest_runs(db: Database, limit: int) -> list[RunSummary]:
    found = rows(db, f"{RUNS} ORDER BY r.created_at DESC LIMIT %s", (limit,))
    return [RunSummary(**row) for row in found]


@router.get("/runs")
def list_runs(db: Database, limit: Annotated[int, Query(ge=1, le=100)] = 25) -> list[RunSummary]:
    return latest_runs(db, limit)


@router.get("/cases/{case_id}/run")
def get_run(case_id: CaseId, db: Database) -> RunView | None:
    """The newest run of a case, or nothing if nobody has investigated it yet."""
    run_id = find_case(db, case_id)["run_id"]
    if run_id is None:
        return None
    values = (run_id,)
    run = rows(db, f"{RUNS} WHERE r.run_id = %s", values)[0]
    steps = rows(
        db,
        """SELECT event_id, step, message, happened_at,
               coalesce(detail->'questions', '{}') AS questions
           FROM ops.audit_events WHERE run_id = %s AND step IS NOT NULL ORDER BY event_id""",
        values,
    )
    tools = rows(
        db,
        """SELECT t.number, t.agent, t.tool, t.called_at, p.display_name AS who
           FROM ops.tool_calls t
           LEFT JOIN core.accounts a ON 'A-' || a.account_id = t.inputs->>'account'
           LEFT JOIN core.entity_profiles p USING (entity_id)
           WHERE run_id = %s ORDER BY t.number""",
        values,
    )
    models = rows(
        db,
        """SELECT agent, provider, model, cached, input_tokens, output_tokens, milliseconds,
               called_at
           FROM ops.llm_calls WHERE run_id = %s AND called_at <= coalesce(
               (SELECT max(happened_at) FROM ops.audit_events
                WHERE run_id = %s AND step = 'ready'), now())
           ORDER BY llm_call_id""",
        (run_id, run_id),
    )
    newest = rows(
        db,
        """SELECT kind, message FROM ops.audit_events WHERE run_id = %s
           ORDER BY event_id DESC LIMIT 1""",
        values,
    )
    findings = rows(db, "SELECT * FROM ops.findings WHERE run_id = %s ORDER BY number", values)
    return RunView(
        **run,
        steps=[Step(**row) for row in steps],
        tools=[ToolUse(**row, text=tool_text(row)) for row in tools],
        models=[ModelUse(**row) for row in models if row["agent"] not in NOT_A_STEP],
        findings=[FindingView(**row) for row in findings],
        waiting=newest[0]["message"] if newest and newest[0]["kind"] == "waiting" else None,
    )


def tool_text(row: dict[str, Any]) -> str:
    return TEXTS.get(row["tool"], "Using a tool").format(who=row["who"] or "an account")
