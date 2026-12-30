"""The open question behind a draft, and questions that analysts ask about a case."""

from alembic import op

revision = "0004"
down_revision = "0003"

CHANGES = """
ALTER TABLE ops.reports ADD open_question text CHECK (open_question <> '');
COMMENT ON COLUMN ops.reports.open_question IS 'What still has to be answered; see D-053';
CREATE TABLE ops.questions (
    question_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id integer NOT NULL REFERENCES ops.cases,
    run_id uuid NOT NULL REFERENCES ops.agent_runs,
    user_id integer NOT NULL REFERENCES ops.users,
    question text NOT NULL CHECK (length(question) BETWEEN 5 AND 500),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'answering', 'answered', 'failed')),
    answer text,
    evidence jsonb NOT NULL DEFAULT '[]',
    notices text[] NOT NULL DEFAULT '{}',
    attempts integer NOT NULL DEFAULT 0,
    run_after timestamptz NOT NULL DEFAULT now(),
    locked_until timestamptz,
    asked_at timestamptz NOT NULL DEFAULT now(),
    answered_at timestamptz,
    CHECK ((status = 'answered') = (answer IS NOT NULL))
);
COMMENT ON COLUMN ops.questions.run_id IS 'The answer may use only the evidence of this run';
CREATE INDEX questions_case_idx ON ops.questions (case_id, question_id);
CREATE INDEX questions_open_idx ON ops.questions (run_after)
    WHERE status IN ('queued', 'answering');
GRANT SELECT, INSERT ON ops.questions TO spur_app;
GRANT UPDATE (status, answer, evidence, notices, attempts, run_after, locked_until, answered_at)
    ON ops.questions TO spur_app;
GRANT SELECT ON ops.questions TO spur_pipeline;
"""


def upgrade() -> None:
    op.execute(CHANGES)


def downgrade() -> None:
    op.execute("DROP TABLE ops.questions; ALTER TABLE ops.reports DROP open_question")
