from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Values come from SPUR_* environment variables, or from .env on a developer machine.

    Each process is given only the passwords it needs, so all of them are optional here.
    """

    model_config = SettingsConfigDict(env_prefix="SPUR_", env_file=".env", extra="ignore")

    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_name: str = "spur"
    owner_password: SecretStr | None = None
    app_password: SecretStr | None = None
    agent_password: SecretStr | None = None
    pipeline_password: SecretStr | None = None
    synth_password: SecretStr | None = None
