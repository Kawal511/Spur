"""Create the database roles and apply migrations. Safe to run repeatedly."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from psycopg import sql

from spur.db.connection import Role, connect, password_for
from spur.settings import Settings

LIMITED_ROLES: tuple[Role, ...] = ("app", "agent", "pipeline", "synth")


def ensure_roles(db_name: str) -> None:
    """Create or update the limited roles and allow only them to connect."""
    settings = Settings()
    with connect("owner", db_name) as conn:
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


def migrate(db_name: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.attributes["db_name"] = db_name
    command.upgrade(config, "head")


def main(db_name: str | None = None) -> None:
    name = db_name or Settings().db_name
    ensure_roles(name)
    migrate(name)


if __name__ == "__main__":
    main()
