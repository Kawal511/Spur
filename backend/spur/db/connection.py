from typing import Literal

import psycopg

from spur.settings import Settings

Role = Literal["owner", "app", "agent", "pipeline", "synth"]


def password_for(role: Role, settings: Settings) -> str:
    secret = getattr(settings, f"{role}_password")
    if secret is None or not secret.get_secret_value():
        raise RuntimeError(f"SPUR_{role.upper()}_PASSWORD is not set for this process")
    return secret.get_secret_value()


def connect(role: Role, db_name: str | None = None, autocommit: bool = False) -> psycopg.Connection:
    """Open a connection as one named role, so every caller states the access it needs."""
    settings = Settings()
    return psycopg.connect(
        host=settings.db_host,
        port=settings.db_port,
        dbname=db_name or settings.db_name,
        user=f"spur_{role}",
        password=password_for(role, settings),
        connect_timeout=5,
        autocommit=autocommit,
    )
