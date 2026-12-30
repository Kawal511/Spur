"""The exam database: a full copy of the real one, so tests never touch what analysts see."""

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import psycopg
from psycopg import errors, sql

from evals.plan import FINAL, PRACTICE, Case, Task, all_tasks, as_json, choose_cases
from spur.agents.prompts import PROMPT_VERSION
from spur.db import setup
from spur.db.connection import connect

EVAL_DB = "spur_eval"
ROOT = Path(__file__).parents[1]
FROZEN = [
    *(ROOT / "backend/spur" / part for part in ("agents", "llm", "tools", "verification")),
    ROOT / "evals/plan.py",
    ROOT / "evals/attacks.py",
]

TABLES = """
CREATE SCHEMA evals;
CREATE TABLE evals.exams (
    exam text PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    fingerprint text NOT NULL,
    models text[] NOT NULL,
    plan jsonb NOT NULL
);
CREATE TABLE evals.cases (
    exam text NOT NULL REFERENCES evals.exams,
    position integer NOT NULL,
    case_id integer NOT NULL REFERENCES ops.cases,
    PRIMARY KEY (exam, case_id)
);
CREATE TABLE evals.tasks (
    task_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    exam text NOT NULL REFERENCES evals.exams,
    part text NOT NULL,
    case_id integer NOT NULL REFERENCES ops.cases,
    system text NOT NULL,
    settings jsonb NOT NULL,
    use_cache boolean NOT NULL,
    run_id uuid REFERENCES ops.agent_runs,
    status text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'done', 'failed')),
    attempts integer NOT NULL DEFAULT 0
);
CREATE TABLE evals.planted (
    exam text NOT NULL REFERENCES evals.exams,
    case_id integer NOT NULL REFERENCES ops.cases,
    kind text NOT NULL,
    claim text NOT NULL,
    stopped_by text CHECK (stopped_by IN ('code', 'model')),
    why text,
    PRIMARY KEY (exam, case_id, kind)
);
CREATE TABLE evals.report_scores (
    run_id uuid PRIMARY KEY REFERENCES ops.agent_runs,
    answers jsonb NOT NULL
);
DROP INDEX ops.one_open_run_per_case;
GRANT USAGE ON SCHEMA evals TO spur_app, spur_pipeline;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA evals TO spur_app;
GRANT UPDATE (run_id, status, attempts) ON evals.tasks TO spur_app;
GRANT SELECT ON ALL TABLES IN SCHEMA evals TO spur_pipeline;
"""


def add_tables(db_name: str) -> None:
    """Several exams may work on the same case, so the rule of one open run is dropped here."""
    with connect("owner", db_name) as conn:
        conn.execute(TABLES)


def create(name: str = EVAL_DB, source: str = "spur") -> None:
    """Copy the database once. An existing copy is never replaced, because it holds results."""
    with connect("owner", "postgres", autocommit=True) as conn:
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            raise SystemExit(f"The database {name} already exists, so nothing was changed.")
        copy = sql.SQL("CREATE DATABASE {} TEMPLATE {} STRATEGY FILE_COPY").format(
            sql.Identifier(name), sql.Identifier(source)
        )
        for attempt in range(10):
            try:
                conn.execute(copy)
                break
            except errors.ObjectInUse:
                if attempt == 9:
                    raise SystemExit(
                        "The main database is in use. Stop the app with 'docker compose stop api "
                        "worker', try again, and start it with 'docker compose start api worker'."
                    ) from None
                time.sleep(1)
    setup.main(name)
    with connect("owner", name) as conn:
        conn.execute(
            """TRUNCATE ops.agent_runs, ops.jobs, ops.tool_calls, ops.llm_calls, ops.llm_cache,
                   ops.findings, ops.reports, ops.decisions, ops.audit_events, ops.sessions,
                   ops.users, ops.questions, checkpoints.checkpoints,
                   checkpoints.checkpoint_blobs, checkpoints.checkpoint_writes"""
        )
    add_tables(name)
    print(f"Created {name}, a copy of {source} without its investigations and users")


def fingerprint() -> str:
    """Changes when a prompt, tool, rule or the exam itself changes."""
    digest = hashlib.sha256(PROMPT_VERSION.encode())
    for place in FROZEN:
        for file in sorted(place.glob("*.py")) if place.is_dir() else [place]:
            digest.update(file.name.encode())
            digest.update(file.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def all_cases(conn: psycopg.Connection) -> list[Case]:
    """Everything needed to draw the exam. Labels are not read here."""
    return [
        Case(*row)
        for row in conn.execute(
            """SELECT case_id, risk::float8,
                   (SELECT count(*) FROM ops.case_alerts a WHERE a.case_id = c.case_id)::integer,
                   last_alert_at
               FROM ops.cases c ORDER BY case_id"""
        )
    ]


def create_exam(exam: str, models: list[str], db_name: str = EVAL_DB) -> int:
    """Fix the cases, tasks, models and code of an exam. The final exam can be created once."""
    final = exam == "final"
    sizes = FINAL if final else PRACTICE
    with connect("app", db_name) as conn:
        if conn.execute("SELECT 1 FROM evals.exams WHERE exam = %s", (exam,)).fetchone():
            raise SystemExit(f"The exam {exam} already exists. Continue it, or choose a new name.")
        cases = choose_cases(all_cases(conn), sizes, practice=not final)
        tasks = all_tasks(cases, sizes, db_name)
        conn.execute(
            "INSERT INTO evals.exams (exam, fingerprint, models, plan) VALUES (%s, %s, %s, %s)",
            (exam, fingerprint(), models, json.dumps(as_json(sizes))),
        )
        with conn.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO evals.cases VALUES (%s, %s, %s)",
                [(exam, position, case.case_id) for position, case in enumerate(cases)],
            )
            cursor.executemany(
                """INSERT INTO evals.tasks (exam, part, case_id, system, settings, use_cache)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                [row(exam, task) for task in tasks],
            )
    return len(tasks)


def row(exam: str, task: Task) -> tuple[Any, ...]:
    return exam, task.part, task.case_id, task.system, json.dumps(task.settings), task.use_cache


def check_exam(exam: str, models: list[str], db_name: str) -> dict[str, Any]:
    """Refuse to continue with other code or models, because the results would be mixed."""
    with connect("app", db_name) as conn:
        found = conn.execute(
            "SELECT fingerprint, models, plan FROM evals.exams WHERE exam = %s", (exam,)
        ).fetchone()
    if found is None:
        raise SystemExit(f"There is no exam called {exam}. Create it first.")
    if found[0] != fingerprint():
        raise SystemExit("The agents, tools or exam plan changed since this exam was created.")
    if found[1] != models:
        raise SystemExit(f"This exam was created for {', '.join(found[1])}.")
    return found[2]
