"""What people can do with a case: start an investigation, and decide."""

import json
from typing import Literal

import psycopg

from spur.agents.records import add_event, set_case_status
from spur.agents.router import System, route

Action = Literal["approve", "edit", "reject"]
Outcome = Literal["close", "monitor", "escalate"]


class NotAllowed(Exception):
    """The case is not in the right state. The text explains what the user can do."""


def lock_case(conn: psycopg.Connection, case_id: int) -> str:
    row = conn.execute(
        "SELECT status FROM ops.cases WHERE case_id = %s FOR UPDATE", (case_id,)
    ).fetchone()
    if row is None:
        raise LookupError(f"Case {case_id} does not exist")
    return row[0]


def start_investigation(
    conn: psycopg.Connection,
    case_id: int,
    user_id: int | None,
    settings: dict[str, object],
    system: System | None = None,
) -> str:
    """Queue one run and return its ID. Fixed rules choose the system unless a person did."""
    status = lock_case(conn, case_id)
    if status not in ("new", "failed"):
        raise NotAllowed(
            f"This case is {status.replace('_', ' ')}, so a new investigation cannot start."
        )
    chosen, why = (system, "you chose it") if system else route(conn, case_id)
    run_id = conn.execute(
        """INSERT INTO ops.agent_runs (case_id, system, settings, requested_by)
           VALUES (%s, %s, %s, %s) RETURNING run_id::text""",
        (case_id, chosen, json.dumps(settings), user_id),
    ).fetchone()[0]
    conn.execute("INSERT INTO ops.jobs (run_id, kind) VALUES (%s, 'investigate')", (run_id,))
    set_case_status(conn, case_id, "queued")
    who = "The agent team" if chosen == "team" else "One agent"
    message = f"The investigation is in the queue. {who} will do it, because {why}"
    add_event(conn, case_id, "queued", message, run_id, user_id, detail={"system": chosen})
    return run_id


def decide(
    conn: psycopg.Connection,
    case_id: int,
    user_id: int,
    action: Action,
    reason: str,
    outcome: Outcome | None = None,
    summary: str | None = None,
) -> int:
    """Save a person's decision at once, then wake the paused run to apply it.

    The decision is stored first, so it is never lost if the worker is stopped.
    """
    if lock_case(conn, case_id) != "awaiting_review":
        raise NotAllowed("This case has no draft waiting for a decision.")
    run_id, recommendation = conn.execute(
        """SELECT run_id::text, recommendation FROM ops.agent_runs
           JOIN ops.reports USING (run_id)
           WHERE case_id = %s AND status = 'awaiting_review' AND version = 1""",
        (case_id,),
    ).fetchone()
    if action == "approve":
        if recommendation is None:
            raise NotAllowed(
                "There is no recommendation to approve. Choose an outcome with edit instead."
            )
        outcome, summary = recommendation, None
    elif action == "edit" and outcome is None:
        raise NotAllowed("Choose close, monitor or escalate when you edit the draft.")
    elif action == "reject":
        outcome, summary = None, None
    decision_id = conn.execute(
        """INSERT INTO ops.decisions (run_id, case_id, user_id, action, outcome, summary, reason)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING decision_id""",
        (run_id, case_id, user_id, action, outcome, summary, reason),
    ).fetchone()[0]
    conn.execute("INSERT INTO ops.jobs (run_id, kind) VALUES (%s, 'decide')", (run_id,))
    set_case_status(conn, case_id, "deciding")
    detail = {"action": action, "outcome": outcome, "reason": reason}
    chosen = f": {outcome}" if outcome else ""
    message = f"Decision saved ({action}{chosen})"
    add_event(conn, case_id, "decision", message, run_id, user_id, detail=detail)
    return decision_id
