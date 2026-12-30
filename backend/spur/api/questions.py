"""Ask a question about a case that has been investigated, and read the answers."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, BeforeValidator, Field

from spur.agents.records import add_event
from spur.api.access import Database, Person, role_needed
from spur.api.cases import READERS, CaseId, find_case, rows
from spur.cases.workflow import lock_case

MAX_QUESTIONS = 20
router = APIRouter(prefix="/cases", tags=["questions"], dependencies=[role_needed(*READERS)])


def one_line(text: Any) -> Any:
    """Replace control characters, which the database refuses, and extra spaces."""
    if not isinstance(text, str):
        return text
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


class QuestionInput(BaseModel):
    question: Annotated[str, BeforeValidator(one_line), Field(min_length=5, max_length=500)]


class QuestionSaved(BaseModel):
    question_id: int
    message: str


class QuestionView(BaseModel):
    question_id: int
    question: str
    status: Literal["queued", "answering", "answered", "failed"]
    answer: str | None
    evidence: list[dict[str, str]]
    notices: list[str]
    username: str
    asked_at: datetime
    answered_at: datetime | None


@router.post("/{case_id}/questions", status_code=status.HTTP_202_ACCEPTED)
def ask_question(
    case_id: CaseId,
    asked: QuestionInput,
    db: Database,
    person: Annotated[Person, role_needed("analyst")],
) -> QuestionSaved:
    """Queue one question about the newest run. The lock stops two clicks adding two questions."""
    try:
        lock_case(db, case_id)
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Case {case_id} does not exist.") from None
    run = db.execute(
        """SELECT run_id, status IN ('awaiting_review', 'completed')
                   AND EXISTS (SELECT 1 FROM ops.tool_calls t WHERE t.run_id = r.run_id),
               (SELECT count(*) FROM ops.questions q WHERE q.run_id = r.run_id),
               EXISTS (SELECT 1 FROM ops.questions q
                   WHERE q.case_id = r.case_id AND q.status IN ('queued', 'answering'))
           FROM ops.agent_runs r WHERE case_id = %s ORDER BY created_at DESC LIMIT 1""",
        (case_id,),
    ).fetchone()
    run_id, finished, used, waiting = run or (None, False, 0, False)
    problem = None
    if not finished:
        problem = "This case has no finished investigation yet. Investigate it first, then ask."
    elif waiting:
        problem = "This case already has an open question. Wait for its answer, then ask again."
    elif used >= MAX_QUESTIONS:
        problem = f"This investigation has reached its limit of {MAX_QUESTIONS} questions."
    if problem:
        raise HTTPException(status.HTTP_409_CONFLICT, problem)
    question_id = db.execute(
        """INSERT INTO ops.questions (case_id, run_id, user_id, question)
           VALUES (%s, %s, %s, %s) RETURNING question_id""",
        (case_id, run_id, person.user_id, asked.question),
    ).fetchone()[0]
    detail = {"question_id": question_id, "question": asked.question}
    message = "Asked a question about the case"
    add_event(db, case_id, "question", message, run_id, person.user_id, detail=detail)
    return QuestionSaved(
        question_id=question_id, message="Your question is in the queue. The answer appears here."
    )


@router.get("/{case_id}/questions")
def get_questions(case_id: CaseId, db: Database) -> list[QuestionView]:
    find_case(db, case_id)
    found = rows(
        db,
        """SELECT question_id, question, status, answer, evidence, notices, username, asked_at,
               answered_at
           FROM ops.questions JOIN ops.users USING (user_id)
           WHERE case_id = %s ORDER BY question_id""",
        (case_id,),
    )
    return [QuestionView(**row) for row in found]
