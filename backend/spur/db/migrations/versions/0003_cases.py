"""Cases, users, agent runs with their evidence, and an audit history nobody can rewrite."""

from alembic import op

revision = "0003"
down_revision = "0002"

TABLES = """
CREATE TABLE ops.users (
    user_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE CHECK (username = lower(username) AND username <> ''),
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('analyst', 'manager', 'admin')),
    active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ops.sessions (
    token_hash text PRIMARY KEY,
    csrf_token text NOT NULL,
    user_id integer NOT NULL REFERENCES ops.users,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE TABLE ops.cases (
    case_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_version text NOT NULL REFERENCES ops.model_versions,
    status text NOT NULL DEFAULT 'new' CHECK (status IN (
        'new', 'queued', 'investigating', 'awaiting_review', 'deciding',
        'closed', 'monitoring', 'escalated', 'failed')),
    risk real NOT NULL CHECK (risk BETWEEN 0 AND 1),
    first_alert_at timestamp NOT NULL,
    last_alert_at timestamp NOT NULL,
    visible_until timestamp NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMENT ON COLUMN ops.cases.visible_until IS 'Agents see no payment after this; see D-042';
CREATE INDEX cases_queue_idx ON ops.cases (model_version, status, risk DESC);
CREATE TABLE ops.case_alerts (
    alert_id integer PRIMARY KEY REFERENCES ops.alerts,
    case_id integer NOT NULL REFERENCES ops.cases
);
CREATE INDEX case_alerts_case_idx ON ops.case_alerts (case_id);
CREATE TABLE ops.case_accounts (
    case_id integer NOT NULL REFERENCES ops.cases,
    account_id integer NOT NULL REFERENCES core.accounts,
    PRIMARY KEY (case_id, account_id)
);
CREATE TABLE ops.agent_runs (
    run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    case_id integer NOT NULL REFERENCES ops.cases,
    system text NOT NULL,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'running', 'awaiting_review', 'completed', 'failed')),
    settings jsonb NOT NULL,
    requested_by integer REFERENCES ops.users,
    missing text[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz
);
CREATE UNIQUE INDEX one_open_run_per_case ON ops.agent_runs (case_id)
    WHERE status IN ('queued', 'running', 'awaiting_review');
CREATE TABLE ops.jobs (
    job_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES ops.agent_runs,
    kind text NOT NULL CHECK (kind IN ('investigate', 'decide')),
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'done', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    run_after timestamptz NOT NULL DEFAULT now(),
    locked_until timestamptz,
    error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, kind)
);
CREATE INDEX jobs_open_idx ON ops.jobs (run_after) WHERE status IN ('queued', 'running');
CREATE TABLE ops.tool_calls (
    run_id uuid NOT NULL REFERENCES ops.agent_runs,
    number integer NOT NULL,
    agent text NOT NULL,
    tool text NOT NULL,
    inputs jsonb NOT NULL,
    facts jsonb NOT NULL,
    record_ids text[] NOT NULL,
    result jsonb NOT NULL,
    called_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, number)
);
COMMENT ON TABLE ops.tool_calls IS 'The evidence ledger: what each tool really returned';
CREATE TABLE ops.llm_calls (
    llm_call_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid REFERENCES ops.agent_runs,
    agent text NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    cached boolean NOT NULL,
    input_tokens integer NOT NULL,
    output_tokens integer NOT NULL,
    milliseconds integer NOT NULL,
    called_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX llm_calls_run_idx ON ops.llm_calls (run_id);
CREATE TABLE ops.llm_cache (
    key text PRIMARY KEY,
    reply jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ops.findings (
    run_id uuid NOT NULL REFERENCES ops.agent_runs,
    number integer NOT NULL,
    agent text NOT NULL,
    claim text NOT NULL,
    stance text NOT NULL CHECK (stance IN ('suspicious', 'innocent', 'neutral')),
    evidence jsonb NOT NULL,
    computed_values jsonb NOT NULL,
    confidence real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    verified boolean NOT NULL,
    problem text,
    PRIMARY KEY (run_id, number),
    CHECK (verified = (problem IS NULL))
);
CREATE TABLE ops.reports (
    report_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES ops.agent_runs,
    version integer NOT NULL,
    written_by integer REFERENCES ops.users,
    recommendation text CHECK (recommendation IN ('close', 'monitor', 'escalate')),
    summary text NOT NULL,
    notices text[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, version)
);
COMMENT ON COLUMN ops.reports.written_by IS 'Empty for the draft written by the agent';
CREATE TABLE ops.decisions (
    decision_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL UNIQUE REFERENCES ops.agent_runs,
    case_id integer NOT NULL REFERENCES ops.cases,
    user_id integer NOT NULL REFERENCES ops.users,
    action text NOT NULL CHECK (action IN ('approve', 'edit', 'reject')),
    outcome text CHECK (outcome IN ('close', 'monitor', 'escalate')),
    summary text,
    reason text NOT NULL CHECK (reason <> ''),
    decided_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((action = 'reject') = (outcome IS NULL))
);
CREATE TABLE ops.audit_events (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id integer REFERENCES ops.cases,
    run_id uuid REFERENCES ops.agent_runs,
    user_id integer REFERENCES ops.users,
    kind text NOT NULL,
    message text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    step text,
    happened_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_id, step)
);
COMMENT ON COLUMN ops.audit_events.step IS 'Stops a repeated agent step being recorded twice';
CREATE INDEX audit_case_idx ON ops.audit_events (case_id, event_id);
"""

PERMISSIONS = """
GRANT SELECT, INSERT ON ops.cases, ops.case_alerts, ops.case_accounts, ops.users, ops.sessions,
    ops.agent_runs, ops.jobs, ops.tool_calls, ops.llm_calls, ops.llm_cache, ops.findings,
    ops.reports, ops.decisions, ops.audit_events TO spur_app;
GRANT UPDATE (status, updated_at) ON ops.cases TO spur_app;
GRANT UPDATE (active) ON ops.users TO spur_app;
GRANT UPDATE (status, missing, started_at, finished_at) ON ops.agent_runs TO spur_app;
GRANT UPDATE (status, attempts, run_after, locked_until, error) ON ops.jobs TO spur_app;
GRANT DELETE ON ops.sessions TO spur_app;
GRANT SELECT ON ops.cases, ops.case_alerts, ops.case_accounts TO spur_agent;
GRANT SELECT ON ops.cases, ops.case_alerts, ops.case_accounts, ops.agent_runs, ops.tool_calls,
    ops.llm_calls, ops.findings, ops.reports, ops.decisions TO spur_pipeline;
"""


def upgrade() -> None:
    """The app may add history but never change it. Agents may only read."""
    op.execute(TABLES)
    op.execute(PERMISSIONS)


def downgrade() -> None:
    op.execute(
        """DROP TABLE ops.audit_events, ops.decisions, ops.reports, ops.findings, ops.llm_cache,
           ops.llm_calls, ops.tool_calls, ops.jobs, ops.agent_runs, ops.case_accounts,
           ops.case_alerts, ops.cases, ops.sessions, ops.users"""
    )
