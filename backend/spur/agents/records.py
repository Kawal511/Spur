"""Save what a run does. Every write can be repeated safely, because a step may run twice."""

import json
from typing import Any
from uuid import UUID

import psycopg

from spur.verification.claims import LedgerEntry


def add_event(
    conn: psycopg.Connection,
    case_id: int,
    kind: str,
    message: str,
    run_id: UUID | str | None = None,
    user_id: int | None = None,
    step: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Add one line of history. A named step of a run is recorded only once."""
    conn.execute(
        """INSERT INTO ops.audit_events (case_id, run_id, user_id, kind, message, detail, step)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
        (case_id, run_id, user_id, kind, message, json.dumps(detail or {}), step),
    )


def add_ledger_entry(conn: psycopg.Connection, run_id: str, agent: str, entry: LedgerEntry) -> None:
    conn.execute(
        """INSERT INTO ops.tool_calls
               (run_id, number, agent, tool, inputs, facts, record_ids, result)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
        (run_id, entry.number, agent, entry.tool, json.dumps(entry.inputs),
         json.dumps(entry.facts), entry.records, json.dumps(entry.rows)),
    )  # fmt: skip


def add_finding(conn: psycopg.Connection, run_id: str, agent: str, finding: dict[str, Any]) -> None:
    conn.execute(
        """INSERT INTO ops.findings (run_id, number, agent, claim, stance, evidence,
               computed_values, confidence, verified, problem)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
        (run_id, finding["number"], agent, finding["claim"], finding["stance"],
         json.dumps(finding["evidence"]), json.dumps(finding["values"]), finding["confidence"],
         finding["problem"] is None, finding["problem"]),
    )  # fmt: skip


def add_report(
    conn: psycopg.Connection,
    run_id: str,
    version: int,
    recommendation: str | None,
    summary: str,
    notices: list[str],
    written_by: int | None = None,
    open_question: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO ops.reports
               (run_id, version, written_by, recommendation, summary, notices, open_question)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
        (run_id, version, written_by, recommendation, summary, notices, open_question),
    )


def set_case_status(conn: psycopg.Connection, case_id: int, status: str) -> None:
    conn.execute(
        "UPDATE ops.cases SET status = %s, updated_at = now() WHERE case_id = %s",
        (status, case_id),
    )
