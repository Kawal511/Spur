"""One line of facts per case, so that lists can show a name and a pattern without the AI."""

from alembic import op

revision = "0005"
down_revision = "0004"

CHANGES = """
CREATE TABLE ops.case_facts (
    case_id integer PRIMARY KEY REFERENCES ops.cases,
    pattern text NOT NULL CHECK (pattern IN (
        'split', 'back', 'collected', 'spread', 'passed', 'none')),
    name text NOT NULL,
    key_fact text NOT NULL,
    flagged integer NOT NULL,
    flagged_usd bigint NOT NULL,
    size integer,
    hours real,
    created_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE ops.case_facts IS 'Written by fixed rules in spur.cases.describe, never by an AI';
CREATE INDEX case_facts_pattern_idx ON ops.case_facts (pattern);
GRANT SELECT, INSERT ON ops.case_facts TO spur_app;
GRANT SELECT ON ops.case_facts TO spur_pipeline;
"""


def upgrade() -> None:
    op.execute(CHANGES)


def downgrade() -> None:
    op.execute("DROP TABLE ops.case_facts")
