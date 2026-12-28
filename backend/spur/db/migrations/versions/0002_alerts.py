"""Risk model versions and the alerts they raise."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    """The app and agents may read alerts. Only the pipeline may add them, and none may edit."""
    op.execute(
        """
        CREATE SCHEMA ops;
        CREATE TABLE ops.model_versions (
            model_version text PRIMARY KEY,
            kind text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            data_sha256 text NOT NULL,
            alert_threshold double precision NOT NULL,
            settings jsonb NOT NULL,
            metrics jsonb NOT NULL
        );
        CREATE TABLE ops.alerts (
            alert_id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            model_version text NOT NULL REFERENCES ops.model_versions,
            transaction_id bigint NOT NULL REFERENCES core.transactions,
            score real NOT NULL CHECK (score BETWEEN 0 AND 1),
            reasons jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (model_version, transaction_id)
        );
        GRANT USAGE ON SCHEMA ops TO spur_app, spur_agent, spur_pipeline;
        GRANT SELECT ON ops.alerts TO spur_app, spur_agent;
        GRANT SELECT ON ops.model_versions TO spur_app;
        GRANT SELECT, INSERT ON ops.model_versions, ops.alerts TO spur_pipeline;
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA ops CASCADE")
