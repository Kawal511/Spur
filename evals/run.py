"""Run an exam. It can be stopped at any time and continues where it was.

uv run python -m evals.run database            copy the main database once
uv run python -m evals.run create practice     draw the cases and freeze the code
uv run python -m evals.run go practice         run or continue
uv run python -m evals.run status practice     show progress and spending
"""

import argparse
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg

from evals import store
from evals.store import EVAL_DB
from spur.agents.single import SingleAgent
from spur.agents.team import TeamAgent
from spur.db.connection import connect
from spur.llm.client import ModelClient
from spur.llm.setup import make_client
from spur.llm.types import ModelBusy, NoAccess
from spur.settings import Settings
from spur.worker import carry_on, open_checkpointer

logger = logging.getLogger("evals")
MAX_ATTEMPTS = 3
LONGEST_PAUSE = 1800.0
SYSTEMS = {"single": SingleAgent, "team": TeamAgent}
MakeClient = Callable[[bool], ModelClient]


@dataclass(frozen=True)
class OpenTask:
    task_id: int
    part: str
    case_id: int
    system: str
    settings: dict[str, Any]
    use_cache: bool
    run_id: str | None
    attempts: int


def next_task(exam: str, db_name: str) -> OpenTask | None:
    with connect("app", db_name) as conn:
        found = conn.execute(
            """SELECT task_id, part, case_id, system, settings, use_cache, run_id::text, attempts
               FROM evals.tasks WHERE exam = %s AND status = 'waiting' ORDER BY task_id LIMIT 1""",
            (exam,),
        ).fetchone()
    return OpenTask(*found) if found else None


def open_run(task: OpenTask, db_name: str) -> str:
    """Link the run to its task in the same step, so a restart always finds it again."""
    if task.run_id:
        return task.run_id
    with connect("app", db_name) as conn:
        run_id = conn.execute(
            """INSERT INTO ops.agent_runs (case_id, system, settings, status, started_at)
               SELECT case_id, system, settings, 'running', now() FROM evals.tasks
               WHERE task_id = %s RETURNING run_id::text""",
            (task.task_id,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE evals.tasks SET run_id = %s WHERE task_id = %s", (run_id, task.task_id)
        )
    return run_id


def close_task(task: OpenTask, run_id: str, status: str, db_name: str) -> None:
    finished = "completed" if status == "done" else "failed"
    with connect("app", db_name) as conn:
        conn.execute(
            "UPDATE evals.tasks SET status = %s WHERE task_id = %s", (status, task.task_id)
        )
        conn.execute(
            "UPDATE ops.agent_runs SET status = %s, finished_at = now() WHERE run_id = %s",
            (finished, run_id),
        )


def do_task(task: OpenTask, client: ModelClient, db_name: str) -> None:
    """Investigate one case. Three errors make the task fail, and the grade counts it as such."""
    run_id = open_run(task, db_name)
    try:
        with open_checkpointer(db_name) as saver:
            graph = SYSTEMS[task.system](client, db_name).build(saver)
            carry_on(graph, run_id, task.case_id, task.settings)
    except (ModelBusy, NoAccess, psycopg.OperationalError):
        raise
    except Exception:
        logger.exception("Task %s, case %s", task.task_id, task.case_id)
        with connect("app", db_name) as conn:
            conn.execute(
                "UPDATE evals.tasks SET attempts = attempts + 1 WHERE task_id = %s",
                (task.task_id,),
            )
        if task.attempts + 1 >= MAX_ATTEMPTS:
            close_task(task, run_id, "failed", db_name)
        return
    close_task(task, run_id, "done", db_name)


def run_exam(
    exam: str,
    make: MakeClient,
    db_name: str = EVAL_DB,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Work through the tasks in order. Usage limits only make it wait."""
    clients = {use_cache: make(use_cache) for use_cache in (True, False)}
    store.check_exam(exam, clients[True].describe(), db_name)
    pauses = 0
    with connect("app", db_name, autocommit=True) as lock:
        if not lock.execute("SELECT pg_try_advisory_lock(hashtext('evals'))").fetchone()[0]:
            raise SystemExit("An exam is already running in another window.")
        while task := next_task(exam, db_name):
            try:
                do_task(task, clients[task.use_cache], db_name)
                pauses = 0
            except ModelBusy as busy:
                pause = min(LONGEST_PAUSE, max(busy.wait_seconds, 30 * 2**pauses))
                pauses += 1
                print(f"Waiting {pause / 60:.0f} min for a usage limit. Work is saved.", flush=True)
                sleep(pause)
                continue
            except psycopg.OperationalError as problem:
                print(f"The database cannot be reached ({type(problem).__name__}). Trying again.")
                sleep(30)
                continue
            print(progress(exam, db_name, clients[True]), flush=True)
    print("Every task is finished.")


def progress(exam: str, db_name: str, client: ModelClient) -> str:
    with connect("app", db_name) as conn:
        done, failed, total = conn.execute(
            """SELECT count(*) FILTER (WHERE status = 'done'),
                   count(*) FILTER (WHERE status = 'failed'), count(*)
               FROM evals.tasks WHERE exam = %s""",
            (exam,),
        ).fetchone()
    spent = sum(client.spent(name) for name in client.budgets)
    return f"{done} of {total} tasks done, {failed} failed, ${spent:.3f} spent in all exams"


def real_client(use_cache: bool) -> ModelClient:
    """One model writes and another one checks. They never replace each other during an exam."""
    settings = Settings()
    return make_client(settings, use_cache, settings.eval_providers, EVAL_DB, fallback=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["database", "create", "go", "status"])
    parser.add_argument("exam", nargs="?", default="practice")
    given = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    if given.action == "database":
        store.create()
        return
    client = real_client(True)
    if given.action == "create":
        count = store.create_exam(given.exam, client.describe())
        print(f"Created {given.exam} with {count} tasks for {', '.join(client.describe())}")
    elif given.action == "status":
        print(progress(given.exam, EVAL_DB, client))
    else:
        try:
            run_exam(given.exam, real_client)
        except NoAccess as problem:
            raise SystemExit(f"Stopped: {problem}. Everything finished so far is saved.") from None
        except KeyboardInterrupt:
            raise SystemExit("Stopped. Run the same command to continue.") from None


if __name__ == "__main__":
    main()
