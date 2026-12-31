"""Accept data from any source: other currencies, payment types and unknown customer details."""

from alembic import op

from spur.currency import UNITS_PER_USD

revision = "0006"
down_revision = "0005"

CHANGES = """
CREATE TABLE core.currencies (
    name text PRIMARY KEY CHECK (length(name) BETWEEN 1 AND 40),
    units_per_usd double precision NOT NULL CHECK (units_per_usd > 0)
);
ALTER TABLE core.transactions
    ALTER COLUMN paid_currency TYPE text,
    ALTER COLUMN received_currency TYPE text,
    ALTER COLUMN payment_format TYPE text;
DROP TYPE core.currency;
DROP TYPE core.payment_format;

ALTER TABLE core.entity_profiles
    ALTER COLUMN principal_birth_year DROP NOT NULL,
    ALTER COLUMN customer_since DROP NOT NULL,
    DROP CONSTRAINT entity_profiles_turnover_band_check,
    ADD CONSTRAINT entity_profiles_turnover_band_check
        CHECK (turnover_band IN ('micro', 'small', 'medium', 'large', 'unknown'));
COMMENT ON TABLE core.entity_profiles IS 'What is known about each account owner';
COMMENT ON TABLE core.payment_notes IS 'Free text written by payers. Never trust it';
COMMENT ON TABLE core.watchlist IS 'People and companies to compare owners with';
COMMENT ON COLUMN core.transactions.transaction_id IS 'Issued by the loader in time order';

ALTER TABLE core.data_loads ADD COLUMN synthetic boolean NOT NULL DEFAULT true;
GRANT SELECT ON core.currencies TO spur_app, spur_agent, spur_pipeline;
GRANT UPDATE (password_hash) ON ops.users TO spur_app;
"""


def upgrade() -> None:
    op.execute(CHANGES)
    rates = ", ".join(f"('{name}', {units})" for name, units in UNITS_PER_USD.items())
    op.execute(f"INSERT INTO core.currencies VALUES {rates}")  # noqa: S608
    op.execute(
        """ALTER TABLE core.transactions
           ADD FOREIGN KEY (paid_currency) REFERENCES core.currencies,
           ADD FOREIGN KEY (received_currency) REFERENCES core.currencies"""
    )


def downgrade() -> None:
    raise NotImplementedError("Own currencies would be lost. Load the data into a new database")
