"""The case queue, the case page and the actions on a case."""

import asyncio
from collections.abc import AsyncIterable
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, status
from fastapi.concurrency import run_in_threadpool
from fastapi.sse import EventSourceResponse, ServerSentEvent
from psycopg.rows import dict_row
from pydantic import BaseModel, BeforeValidator, Field, computed_field

from spur.agents.router import System
from spur.api.access import Database, Person, role_needed
from spur.api.text import one_line, several_lines
from spur.cases import workflow
from spur.cases.describe import Pattern
from spur.currency import in_usd
from spur.db.connection import connect

READERS = ("analyst", "manager")
router = APIRouter(prefix="/cases", tags=["cases"], dependencies=[role_needed(*READERS)])
CaseId = Annotated[int, Path(ge=1, le=2**31 - 1)]
Status = Literal[
    "new", "queued", "investigating", "awaiting_review", "deciding",
    "closed", "monitoring", "escalated", "failed",
]  # fmt: skip
RiskWord = Literal["high", "medium", "low"]
RISK_BANDS: dict[RiskWord, tuple[float, float]] = {
    "high": (0.8, 1.01), "medium": (0.4, 0.8), "low": (0.0, 0.4),
}  # fmt: skip
WORKING = ("queued", "investigating", "deciding")
POLL_SECONDS = 1.0
LONGEST_STREAM = 300


def risk_word(risk: float) -> RiskWord:
    return next(word for word, (low, high) in RISK_BANDS.items() if low <= risk < high)


class CaseSummary(BaseModel):
    case_id: int
    status: Status
    risk_percent: float
    risk_word: RiskWord
    alerts: int
    accounts: int
    first_alert_at: datetime
    last_alert_at: datetime
    recommendation: workflow.Outcome | None
    name: str | None
    pattern: Pattern | None
    key_fact: str | None
    flagged_usd: int | None
    size: int | None
    hours: float | None


class CasePage(BaseModel):
    total: int
    cases: list[CaseSummary]


class AlertView(BaseModel):
    transaction_id: int
    risk_percent: float
    reasons: list[str]


class Report(BaseModel):
    version: int
    written_by: str
    is_draft: bool
    recommendation: workflow.Outcome | None
    open_question: str | None
    summary: str
    notices: list[str]
    created_at: datetime


class Usage(BaseModel):
    model_calls: int
    input_tokens: int
    output_tokens: int


class DecisionView(BaseModel):
    username: str
    action: workflow.Action
    outcome: workflow.Outcome | None
    reason: str
    decided_at: datetime


class CaseDetail(CaseSummary):
    run_id: UUID | None
    system: System | None
    models: list[str]
    usage: Usage
    alert_list: list[AlertView]
    report: Report | None
    decision: DecisionView | None
    visible_until: datetime
    disclaimer: str = "AI drafts can be wrong until a person has reviewed them."
    synthetic: bool
    score_is_chance: bool


class AccountView(BaseModel):
    account_id: int
    in_case: bool
    owner: str
    bank: str
    kind: str


class PaymentView(BaseModel):
    transaction_id: int
    occurred_at: datetime
    from_account_id: int
    to_account_id: int
    paid: str
    paid_currency: str
    received: str
    received_currency: str
    payment_format: str
    note: str | None
    is_alert: bool
    from_owner: str
    to_owner: str

    @computed_field
    @property
    def about_usd(self) -> float:
        return round(in_usd(float(self.paid), self.paid_currency), 2)


class Graph(BaseModel):
    accounts: list[AccountView]
    payments: list[PaymentView]


class PaymentPage(BaseModel):
    total: int
    payments: list[PaymentView]


class FindingView(BaseModel):
    number: int
    agent: str
    claim: str
    stance: Literal["suspicious", "innocent", "neutral"]
    evidence: list[dict[str, str]]
    computed_values: dict[str, Any]
    confidence: float
    verified: bool
    problem: str | None


class EventView(BaseModel):
    event_id: int
    happened_at: datetime
    kind: str
    message: str
    username: str | None
    detail: dict[str, Any]


class InvestigationInput(BaseModel):
    system: System | None = Field(default=None, description="Leave empty to let the rules choose")


class Started(BaseModel):
    run_id: UUID
    message: str


class DecisionInput(BaseModel):
    action: workflow.Action
    reason: Annotated[str, BeforeValidator(several_lines)] = Field(min_length=5, max_length=2000)
    outcome: workflow.Outcome | None = None
    summary: Annotated[str | None, BeforeValidator(several_lines)] = Field(
        default=None, min_length=1, max_length=5000
    )


class DecisionSaved(BaseModel):
    decision_id: int
    message: str


SUMMARY = """
SELECT c.case_id, c.status, round((100 * c.risk)::numeric, 1)::float8 AS risk_percent, c.risk,
    c.first_alert_at, c.last_alert_at, c.visible_until,
    (SELECT count(*) FROM ops.case_alerts a WHERE a.case_id = c.case_id) AS alerts,
    (SELECT count(*) FROM ops.case_accounts a WHERE a.case_id = c.case_id) AS accounts,
    latest.run_id, latest.system, report.recommendation,
    f.name, f.pattern, f.key_fact, f.flagged_usd, f.size, f.hours::float8 AS hours
FROM ops.cases c
LEFT JOIN ops.case_facts f ON f.case_id = c.case_id
LEFT JOIN LATERAL (
    SELECT run_id, system FROM ops.agent_runs r WHERE r.case_id = c.case_id
    ORDER BY created_at DESC LIMIT 1
) latest ON true
LEFT JOIN LATERAL (
    SELECT recommendation FROM ops.reports p WHERE p.run_id = latest.run_id
    ORDER BY version DESC LIMIT 1
) report ON true
"""
ORDERS = {
    "risk": "c.risk DESC, c.case_id",
    "newest": "c.last_alert_at DESC, c.case_id",
    "oldest": "c.last_alert_at, c.case_id",
    "amount": "f.flagged_usd DESC NULLS LAST, c.case_id",
    "fastest": "f.hours NULLS LAST, c.case_id",
}
PAYMENTS = """
SELECT t.transaction_id, t.occurred_at, t.from_account_id, t.to_account_id,
    trim_scale(t.amount_paid)::text AS paid, t.paid_currency::text,
    trim_scale(t.amount_received)::text AS received, t.received_currency::text,
    t.payment_format::text, n.note, a.alert_id IS NOT NULL AS is_alert,
    (SELECT p.display_name FROM core.accounts o JOIN core.entity_profiles p USING (entity_id)
        WHERE o.account_id = t.from_account_id) AS from_owner,
    (SELECT p.display_name FROM core.accounts o JOIN core.entity_profiles p USING (entity_id)
        WHERE o.account_id = t.to_account_id) AS to_owner
FROM ops.cases c
CROSS JOIN LATERAL (
    SELECT t.* FROM ops.case_accounts m JOIN core.transactions t
        ON t.from_account_id = m.account_id WHERE m.case_id = c.case_id
    UNION
    SELECT t.* FROM ops.case_accounts m JOIN core.transactions t
        ON t.to_account_id = m.account_id WHERE m.case_id = c.case_id
) t
LEFT JOIN core.payment_notes n USING (transaction_id)
LEFT JOIN (ops.case_alerts ca JOIN ops.alerts a USING (alert_id))
    ON ca.case_id = c.case_id AND a.transaction_id = t.transaction_id
WHERE c.case_id = %(case)s AND t.in_main_period AND t.occurred_at <= c.visible_until
"""


def rows(db: Database, query: str, values: Any = None) -> list[dict[str, Any]]:
    with db.cursor(row_factory=dict_row) as cursor:
        return cursor.execute(query, values).fetchall()


def find_case(db: Database, case_id: int) -> dict[str, Any]:
    found = rows(db, SUMMARY + "WHERE c.case_id = %s", (case_id,))
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Case {case_id} does not exist.")
    return found[0] | {"risk_word": risk_word(found[0]["risk"])}


class CaseFilter(BaseModel):
    """What a person chose above a list of cases."""

    status: Status | None = None
    risk: RiskWord | None = None
    pattern: Pattern | None = None
    day: date | None = None
    q: Annotated[str, BeforeValidator(one_line)] = Field(
        default="", max_length=80, description="Part of a name, or a case number"
    )

    def where(self) -> tuple[str, dict[str, Any]]:
        """Only cases of the newest risk model. The words are values, never part of the query."""
        parts = [
            """c.model_version = (
                SELECT model_version FROM ops.cases ORDER BY case_id DESC LIMIT 1)"""
        ]
        values: dict[str, Any] = {}
        if self.status:
            parts.append("c.status = %(status)s")
            values["status"] = self.status
        if self.risk:
            parts.append("c.risk >= %(low)s AND c.risk < %(high)s")
            values["low"], values["high"] = RISK_BANDS[self.risk]
        if self.pattern:
            parts.append("f.pattern = %(pattern)s")
            values["pattern"] = self.pattern
        if self.day:
            parts.append("c.last_alert_at::date = %(day)s")
            values["day"] = self.day
        if words := self.q.strip().lower().removeprefix("case ").strip():
            parts.append("(strpos(lower(f.name), %(words)s) > 0 OR c.case_id::text = %(words)s)")
            values["words"] = words
        return " AND ".join(parts), values


Chosen = Annotated[CaseFilter, Depends()]


def summaries(db: Database, tail: str, values: dict[str, Any]) -> list[CaseSummary]:
    found = rows(db, f"{SUMMARY} {tail}", values)
    return [CaseSummary(**row, risk_word=risk_word(row["risk"])) for row in found]


@router.get("")
def list_cases(
    db: Database,
    chosen: Chosen,
    order: Literal["risk", "newest", "oldest", "amount", "fastest"] = "risk",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> CasePage:
    """Show the cases of the newest risk model."""
    where, values = chosen.where()
    total = rows(
        db,
        f"""SELECT count(*) AS n FROM ops.cases c
            LEFT JOIN ops.case_facts f USING (case_id) WHERE {where}""",  # noqa: S608
        values,
    )[0]["n"]
    tail = f"WHERE {where} ORDER BY {ORDERS[order]} LIMIT %(limit)s OFFSET %(offset)s"
    cases = summaries(db, tail, values | {"limit": limit, "offset": offset})
    return CasePage(total=total, cases=cases)


@router.get("/{case_id}")
def get_case(case_id: CaseId, db: Database) -> CaseDetail:
    case = find_case(db, case_id)
    alerts = rows(
        db,
        """SELECT transaction_id, round((100 * score)::numeric, 1)::float8 AS risk_percent,
               ARRAY(SELECT r->>'text' FROM jsonb_array_elements(reasons) r) AS reasons
           FROM ops.case_alerts JOIN ops.alerts USING (alert_id)
           WHERE case_id = %s ORDER BY score DESC, transaction_id""",
        (case_id,),
    )
    reports = rows(
        db,
        """SELECT version, coalesce(username, 'AI agent') AS written_by, recommendation, summary,
               open_question, notices, p.created_at,
               NOT EXISTS (SELECT 1 FROM ops.decisions d
                   WHERE d.run_id = p.run_id AND d.action <> 'reject') AS is_draft
           FROM ops.reports p LEFT JOIN ops.users u ON u.user_id = p.written_by
           WHERE run_id = %s ORDER BY version DESC LIMIT 1""",
        (case["run_id"],),
    )
    usage = rows(
        db,
        """SELECT count(*) AS model_calls, coalesce(sum(input_tokens), 0) AS input_tokens,
               coalesce(sum(output_tokens), 0) AS output_tokens
           FROM ops.llm_calls WHERE run_id = %s AND NOT cached""",
        (case["run_id"],),
    )[0]
    models = rows(
        db,
        """SELECT DISTINCT provider || ':' || model AS name FROM ops.llm_calls
           WHERE run_id = %s ORDER BY name""",
        (case["run_id"],),
    )
    decisions = rows(
        db,
        """SELECT username, action, outcome, reason, decided_at
           FROM ops.decisions JOIN ops.users USING (user_id) WHERE run_id = %s""",
        (case["run_id"],),
    )
    about = rows(
        db,
        """SELECT coalesce((metrics->>'measured')::boolean, true) AS score_is_chance,
               (SELECT coalesce(bool_or(synthetic), false) FROM core.data_loads) AS synthetic
           FROM ops.cases JOIN ops.model_versions USING (model_version) WHERE case_id = %s""",
        (case_id,),
    )[0]
    return CaseDetail(
        **case,
        **about,
        models=[row["name"] for row in models],
        usage=Usage(**usage),
        alert_list=[AlertView(**row) for row in alerts],
        report=Report(**reports[0]) if reports else None,
        decision=DecisionView(**decisions[0]) if decisions else None,
    )


@router.get("/{case_id}/transactions")
def get_transactions(
    case_id: CaseId,
    db: Database,
    only_alerts: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> PaymentPage:
    find_case(db, case_id)
    where = " AND a.alert_id IS NOT NULL" if only_alerts else ""
    values = {"case": case_id, "limit": limit, "offset": offset}
    total = rows(db, f"SELECT count(*) AS n FROM ({PAYMENTS}{where}) AS found", values)[0]["n"]  # noqa: S608
    found = rows(
        db,
        f"{PAYMENTS}{where} ORDER BY t.occurred_at DESC, t.transaction_id "
        "LIMIT %(limit)s OFFSET %(offset)s",
        values,
    )
    return PaymentPage(total=total, payments=[PaymentView(**row) for row in found])


@router.get("/{case_id}/graph")
def get_graph(case_id: CaseId, db: Database) -> Graph:
    """The flagged payments, and every payment between two of the case's own accounts."""
    find_case(db, case_id)
    inside = """ AND t.from_account_id <> t.to_account_id AND (a.alert_id IS NOT NULL OR (
        EXISTS (SELECT 1 FROM ops.case_accounts m
            WHERE m.case_id = c.case_id AND m.account_id = t.from_account_id)
        AND EXISTS (SELECT 1 FROM ops.case_accounts m
            WHERE m.case_id = c.case_id AND m.account_id = t.to_account_id)))
        ORDER BY t.occurred_at, t.transaction_id"""
    payments = rows(db, PAYMENTS + inside, {"case": case_id})
    accounts = rows(
        db,
        """SELECT a.account_id, true AS in_case, p.display_name AS owner, b.name AS bank, e.kind
           FROM ops.case_accounts m JOIN core.accounts a USING (account_id)
           JOIN core.banks b USING (bank_id) JOIN core.entities e USING (entity_id)
           JOIN core.entity_profiles p USING (entity_id)
           WHERE m.case_id = %s ORDER BY a.account_id""",
        (case_id,),
    )
    return Graph(
        accounts=[AccountView(**row) for row in accounts],
        payments=[PaymentView(**row) for row in payments],
    )


@router.get("/{case_id}/findings")
def get_findings(case_id: CaseId, db: Database) -> list[FindingView]:
    """Include claims that failed the checks, with the reason, so nothing is hidden."""
    run_id = find_case(db, case_id)["run_id"]
    found = rows(db, "SELECT * FROM ops.findings WHERE run_id = %s ORDER BY number", (run_id,))
    return [FindingView(**row) for row in found]


@router.get("/{case_id}/audit")
def get_audit(case_id: CaseId, db: Database) -> list[EventView]:
    find_case(db, case_id)
    return [EventView(**row) for row in events_after(db, case_id, 0)]


def events_after(db: Database, case_id: int, last: int) -> list[dict[str, Any]]:
    return rows(
        db,
        """SELECT event_id, happened_at, kind, message, username, detail
           FROM ops.audit_events LEFT JOIN ops.users USING (user_id)
           WHERE case_id = %s AND event_id > %s ORDER BY event_id""",
        (case_id, last),
    )


def look_for_news(case_id: int, last: int) -> tuple[str | None, list[dict[str, Any]]]:
    with connect("app") as conn:
        row = conn.execute("SELECT status FROM ops.cases WHERE case_id = %s", (case_id,)).fetchone()
        return (row[0] if row else None), events_after(conn, case_id, last)


@router.get("/{case_id}/events", response_class=EventSourceResponse)
async def stream_events(
    case_id: CaseId, last_event_id: Annotated[int, Header(ge=0)] = 0
) -> AsyncIterable[ServerSentEvent]:
    """Send each step as it happens, and end once the case waits for a person.

    After a lost connection the browser sends the last event it saw, so nothing is missed. The
    connection ends after five minutes, so that the browser has to show a valid session again.
    """
    last = last_event_id
    for _ in range(LONGEST_STREAM):
        case_status, news = await run_in_threadpool(look_for_news, case_id, last)
        for row in news:
            last = row["event_id"]
            yield ServerSentEvent(
                data=EventView(**row).model_dump(mode="json"), event="step", id=str(last)
            )
        if case_status not in WORKING:
            yield ServerSentEvent(data={"status": case_status}, event="finished")
            return
        await asyncio.sleep(POLL_SECONDS)


@router.post("/{case_id}/investigate", status_code=status.HTTP_202_ACCEPTED)
def investigate(
    case_id: CaseId,
    db: Database,
    person: Annotated[Person, role_needed("analyst")],
    choice: InvestigationInput | None = None,
) -> Started:
    try:
        run_id = workflow.start_investigation(
            db, case_id, person.user_id, {}, choice.system if choice else None
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Case {case_id} does not exist.") from None
    except workflow.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    return Started(run_id=UUID(run_id), message="The investigation is in the queue.")


@router.post("/{case_id}/decision", status_code=status.HTTP_202_ACCEPTED)
def decide(
    case_id: CaseId,
    decision: DecisionInput,
    db: Database,
    person: Annotated[Person, role_needed("analyst")],
) -> DecisionSaved:
    try:
        decision_id = workflow.decide(db, case_id, person.user_id, **decision.model_dump())
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Case {case_id} does not exist.") from None
    except workflow.NotAllowed as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from None
    return DecisionSaved(decision_id=decision_id, message="Your decision is saved.")
