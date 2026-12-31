"""Read the settings file that says which of your columns means what."""

import tomllib
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Name = Annotated[str, Field(min_length=1, max_length=200)]


class DataError(RuntimeError):
    """Something in the settings or the data must be fixed first."""


class Section(BaseModel):
    """Unknown settings are refused, so a spelling mistake is never ignored."""

    model_config = ConfigDict(extra="forbid")


class Source(Section):
    file: Path | None = None
    query: str | None = None

    @model_validator(mode="after")
    def one_source(self) -> Self:
        if (self.file is None) == (self.query is None):
            raise ValueError("give either file or query")
        return self

    def columns(self) -> dict[str, str]:
        """Our name for each column that was given, and its name in the source."""
        given = self.model_dump(exclude={"file", "query"}, exclude_none=True)
        return {ours: theirs for ours, theirs in given.items() if isinstance(theirs, str)}


class Payments(Source):
    time: Name
    from_account: Name
    to_account: Name
    amount: Name
    currency: Name | None = None
    from_bank: Name | None = None
    to_bank: Name | None = None
    amount_received: Name | None = None
    currency_received: Name | None = None
    type: Name | None = None
    note: Name | None = None
    label: Name | None = None


class Accounts(Source):
    account: Name
    bank: Name | None = None
    owner: Name | None = None
    owner_name: Name | None = None
    owner_kind: Name | None = None
    contact_name: Name | None = None
    birth_year: Name | None = None
    sector: Name | None = None
    size: Name | None = None
    segment: Name | None = None
    customer_since: Name | None = None


class Watchlist(Source):
    name: Name
    birth_year: Name | None = None
    reason: Name | None = None


class Reading(Section):
    """How to understand the values."""

    time_format: str | None = None
    decimal_comma: bool = False
    default_currency: str = "USD"
    laundering_values: list[str] = ["1", "true", "yes", "y"]
    skip_bad_rows: bool = False


class Training(Section):
    alerts_per_day: Annotated[int, Field(ge=1, le=10_000)] = 50


class Settings(Section):
    name: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")]
    synthetic: bool = False
    payments: Payments
    accounts: Accounts | None = None
    watchlist: Watchlist | None = None
    reading: Reading = Reading()
    training: Training = Training()
    units_per_usd: dict[str, Annotated[float, Field(gt=0)]] = {}
    payment_types: dict[str, str] = {}

    @property
    def folder(self) -> Path:
        """Everything made from this data stays here. Git ignores the whole data folder."""
        return Path("data/own") / self.name


def read_settings(path: Path) -> Settings:
    """File names inside the settings are looked up from the folder that holds the settings."""
    if not path.exists():
        raise DataError(f"{path} does not exist. Create it with: python -m own_data start")
    try:
        found = Settings.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except tomllib.TOMLDecodeError as error:
        raise DataError(f"{path.name} is not valid TOML: {error}") from None
    except ValidationError as error:
        problems = [
            f"  {'.'.join(str(part) for part in e['loc'])}: {e['msg']}" for e in error.errors()
        ]
        raise DataError("\n".join([f"{path.name} needs changes:", *problems])) from None
    for source in (found.payments, found.accounts, found.watchlist):
        if source and source.file:
            source.file = (path.parent / source.file).resolve()
            if not source.file.is_file():
                raise DataError(f"The file {source.file} does not exist")
    return found
