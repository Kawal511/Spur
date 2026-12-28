from alembic import context
from sqlalchemy import create_engine, pool

from spur.db.connection import connect

db_name = context.config.attributes["db_name"]
engine = create_engine(
    "postgresql+psycopg://", creator=lambda: connect("owner", db_name), poolclass=pool.NullPool
)

with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
