"""Run queued investigations. Several workers may run at once: each job has one owner at a time."""

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from psycopg.rows import dict_row

from spur.agents import records
from spur.agents.base import CaseAgent
from spur.agents.questions import CaseAnswerer
from spur.agents.single import SingleAgent
from spur.agents.team import TeamAgent
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.setup import make_client
from spur.llm.types import ModelBusy

logger = logging.getLogger("spur.worker")
LEASE_SECONDS = 60
MAX_ATTEMPTS = 3

CLAIM = """
UPDATE ops.jobs SET status = 'running', attempts = attempts + 1,
    locked_until = now() + make_interval(secs => %(lease)s)
WHERE job_id = (
    SELECT j.job_id FROM ops.jobs j
    WHERE ((j.status = 'queued' AND j.run_after <= now())
            OR (j.status = 'running' AND j.locked_until < now()))
        AND NOT EXISTS (
            SELECT 1 FROM ops.jobs o WHERE o.run_id = j.run_id AND o.job_id <> j.job_id
                AND o.status = 'running' AND o.locked_until >= now())
    ORDER BY j.kind = 'decide' DESC, j.run_after, j.job_id
    FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING job_id, run_id::text, kind, attempts
"""


@dataclass(frozen=True)
class Job:
    job_id: int
    run_id: str
    kind: str
    attempts: int


@contextmanager
def open_checkpointer(db_name: str | None = None) -> Iterator[PostgresSaver]:
    """LangGraph keeps its saved states in their own schema. Only plain data may be loaded."""
    with connect("app", db_name, autocommit=True) as conn:
        conn.execute("SET search_path TO checkpoints")
        conn.row_factory = dict_row  # type: ignore[assignment]
        yield PostgresSaver(conn, serde=JsonPlusSerializer(allowed_msgpack_modules=None))  # type: ignore[arg-type]


def carry_on(
    graph: CompiledStateGraph, run_id: str, case_id: int, settings: dict[str, Any]
) -> None:
    """Start a run, or continue it after its last saved step, until it waits for a person."""
    config: Any = {"configurable": {"thread_id": run_id}}
    saved = graph.get_state(config)
    if not saved.values:
        start = {
            "run_id": run_id, "case_id": case_id, "hidden": settings.get("hidden", []),
            "planted_notes": settings.get("planted_notes", {}),
            "without": settings.get("without", []),
        }  # fmt: skip
        graph.invoke(start, config)
    elif saved.next and not saved.interrupts:
        graph.invoke(None, config)


class Worker:
    def __init__(self, client: ModelClient, db_name: str | None = None) -> None:
        self.db_name = db_name
        self.agents: dict[str, CaseAgent] = {
            "single": SingleAgent(client, db_name), "team": TeamAgent(client, db_name),
        }  # fmt: skip
        self.answerer = CaseAnswerer(client, db_name)

    def work_once(self) -> bool:
        """Answer a question first, because a person is waiting. Otherwise take one job."""
        if self.answerer.answer_once():
            return True
        with connect("app", self.db_name) as conn:
            row = conn.execute(CLAIM, {"lease": LEASE_SECONDS}).fetchone()
        if row is None:
            return False
        job = Job(*row)
        finished = threading.Event()
        heartbeat = threading.Thread(target=self._keep_lease, args=(job, finished), daemon=True)
        heartbeat.start()
        try:
            with open_checkpointer(self.db_name) as saver:
                self._run(job, self._agent_for(job).build(saver))
        except ModelBusy as busy:
            self._postpone(job, busy.wait_seconds)
        except Exception:
            logger.exception("Job %s failed", job.job_id)
            self._failed(job)
        finally:
            finished.set()
            heartbeat.join()
        return True

    def _agent_for(self, job: Job) -> CaseAgent:
        with connect("app", self.db_name) as conn:
            system = conn.execute(
                "SELECT system FROM ops.agent_runs WHERE run_id = %s", (job.run_id,)
            ).fetchone()[0]
        return self.agents[system]

    def _run(self, job: Job, graph: CompiledStateGraph) -> None:
        """Start, continue or finish the run, depending on what was saved before."""
        config: Any = {"configurable": {"thread_id": job.run_id}}
        with connect("app", self.db_name) as conn:
            case_id, settings, decision = conn.execute(
                """SELECT r.case_id, r.settings, d.decision_id
                   FROM ops.agent_runs r LEFT JOIN ops.decisions d USING (run_id)
                   WHERE run_id = %s""",
                (job.run_id,),
            ).fetchone()
            if job.kind == "investigate":
                conn.execute(
                    """UPDATE ops.agent_runs SET status = 'running',
                           started_at = coalesce(started_at, now())
                       WHERE run_id = %s AND status IN ('queued', 'running')""",
                    (job.run_id,),
                )
                conn.execute(
                    """UPDATE ops.cases SET status = 'investigating', updated_at = now()
                       WHERE case_id = %s AND status = 'queued'""",
                    (case_id,),
                )
        carry_on(graph, job.run_id, case_id, settings)
        if job.kind == "decide" and graph.get_state(config).next:
            graph.invoke(Command(resume=decision), config)
        with connect("app", self.db_name) as conn:
            if job.kind == "investigate":
                self._ready_for_review(conn, job, case_id)
            conn.execute(
                "UPDATE ops.jobs SET status = 'done', error = NULL WHERE job_id = %s",
                (job.job_id,),
            )

    def _ready_for_review(self, conn: psycopg.Connection, job: Job, case_id: int) -> None:
        """The analyst may decide only after the pause has been saved."""
        conn.execute(
            """UPDATE ops.agent_runs SET status = 'awaiting_review'
               WHERE run_id = %s AND status = 'running'""",
            (job.run_id,),
        )
        conn.execute(
            """UPDATE ops.cases SET status = 'awaiting_review', updated_at = now()
               WHERE case_id = %s AND status = 'investigating'""",
            (case_id,),
        )
        records.add_event(
            conn, case_id, "ready_for_review", "The draft is ready for your review",
            job.run_id, step="ready",
        )  # fmt: skip

    def _keep_lease(self, job: Job, finished: threading.Event) -> None:
        """Show that this worker is alive. If it stops, another worker may take the job."""
        while not finished.wait(LEASE_SECONDS / 4):
            try:
                with connect("app", self.db_name) as conn:
                    conn.execute(
                        """UPDATE ops.jobs
                           SET locked_until = now() + make_interval(secs => %s)
                           WHERE job_id = %s AND status = 'running'""",
                        (LEASE_SECONDS, job.job_id),
                    )
            except psycopg.Error:
                logger.warning("Could not renew job %s", job.job_id)

    def _postpone(self, job: Job, seconds: float) -> None:
        """Waiting for a free limit is not a failure, so it does not use up an attempt."""
        with connect("app", self.db_name) as conn:
            conn.execute(
                """UPDATE ops.jobs SET status = 'queued', attempts = attempts - 1,
                       run_after = now() + make_interval(secs => %s) WHERE job_id = %s""",
                (seconds, job.job_id),
            )
            case_id = self._case_of(conn, job)
            minutes = max(1, round(seconds / 60))
            records.add_event(
                conn, case_id, "waiting",
                f"Waiting about {minutes} min for the AI model's usage limit. Work so far is saved",
                job.run_id,
            )  # fmt: skip

    def _failed(self, job: Job) -> None:
        """Try again later. A saved decision is never given up, an investigation is after three."""
        give_up = job.kind == "investigate" and job.attempts >= MAX_ATTEMPTS
        with connect("app", self.db_name) as conn:
            case_id = self._case_of(conn, job)
            conn.execute(
                """UPDATE ops.jobs SET status = %s, error = 'See the worker log',
                       run_after = now() + make_interval(secs => %s) WHERE job_id = %s""",
                ("failed" if give_up else "queued", 5 * 2 ** min(job.attempts, 6), job.job_id),
            )
            if not give_up:
                return
            conn.execute(
                """UPDATE ops.agent_runs SET status = 'failed', finished_at = now()
                   WHERE run_id = %s""",
                (job.run_id,),
            )
            records.set_case_status(conn, case_id, "failed")
            records.add_event(
                conn, case_id, "failed",
                "The investigation stopped because of an error. You can start it again",
                job.run_id, step="failed",
            )  # fmt: skip

    def _case_of(self, conn: psycopg.Connection, job: Job) -> int:
        return conn.execute(
            "SELECT case_id FROM ops.agent_runs WHERE run_id = %s", (job.run_id,)
        ).fetchone()[0]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    client = make_client()
    logger.info("Ready, using %s", ", ".join(client.describe()))
    worker = Worker(client)
    while True:
        try:
            busy = worker.work_once()
        except psycopg.Error:
            logger.exception("The database cannot be reached; trying again")
            busy = False
        if not busy:
            time.sleep(1)


if __name__ == "__main__":
    main()
