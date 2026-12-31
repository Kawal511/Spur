"""Create the database roles and apply migrations. Safe to run repeatedly."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.rows import dict_row

from spur.db.connection import Role, connect, password_for
from spur.settings import Settings

LIMITED_ROLES: tuple[Role, ...] = ("app", "agent", "pipeline", "synth")


def ensure_roles(db_name: str) -> None:
    """Create or update the limited roles and allow only them to connect.

    Roles belong to the whole server, so the lock makes setups of other databases wait their turn.
    """
    settings = Settings()
    with connect("owner", db_name) as conn:
        conn.execute("LOCK TABLE pg_catalog.pg_authid IN SHARE ROW EXCLUSIVE MODE")
        for role in LIMITED_ROLES:
            name = sql.Identifier(f"spur_{role}")
            exists = conn.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = %s", (f"spur_{role}",)
            ).fetchone()
            conn.execute(
                sql.SQL("{} ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
                    sql.SQL("ALTER" if exists else "CREATE"),
                    name,
                    sql.Literal(password_for(role, settings)),
                )
            )
            conn.execute(
                sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(
                    sql.Identifier(db_name), name
                )
            )
        conn.execute(
            sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(db_name))
        )


def ensure_database(db_name: str) -> None:
    """Create the database if SPUR_DB_NAME names a new one."""
    with connect("owner", "postgres", autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (db_name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))


def migrate(db_name: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["db_name"] = db_name
    command.upgrade(config, "head")


def create_checkpoint_tables(db_name: str) -> None:
    """Let LangGraph create its own tables, in a schema of their own that the worker can use."""
    with connect("owner", db_name, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS checkpoints")
        conn.execute("SET search_path TO checkpoints")
        conn.row_factory = dict_row  # type: ignore[assignment]
        PostgresSaver(conn).setup()  # type: ignore[arg-type]
        conn.execute("GRANT USAGE ON SCHEMA checkpoints TO spur_app")
        conn.execute(
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA checkpoints TO spur_app"
        )


def main(db_name: str | None = None) -> None:
    name = db_name or Settings().db_name
    ensure_database(name)
    ensure_roles(name)
    migrate(name)
    create_checkpoint_tables(name)


if __name__ == "__main__":
    main()
