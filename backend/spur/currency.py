"""Exchange rates. The database holds the rates of the loaded data; these are the defaults."""

from functools import lru_cache

import psycopg

from spur.db.connection import connect

UNITS_PER_USD = {
    "US Dollar": 1.0, "Australian Dollar": 1.4128, "Bitcoin": 0.0000841609, "Brazil Real": 5.6465,
    "Canadian Dollar": 1.3193, "Euro": 0.8534, "Mexican Peso": 21.1431, "Ruble": 77.804,
    "Rupee": 73.444, "Saudi Riyal": 3.7511, "Shekel": 3.377, "Swiss Franc": 0.915,
    "UK Pound": 0.7742, "Yen": 105.4, "Yuan": 6.6976,
}  # fmt: skip


@lru_cache(maxsize=1)
def loaded_rates() -> dict[str, float]:
    """The rates of the loaded data. Read once, so restart the app after loading other data."""
    try:
        with connect("app") as conn:
            rows = conn.execute("SELECT name, units_per_usd FROM core.currencies").fetchall()
    except psycopg.errors.UndefinedTable:
        return UNITS_PER_USD
    return UNITS_PER_USD | {name: float(units) for name, units in rows}


def in_usd(amount: float, currency: str) -> float:
    return amount / loaded_rates()[currency]
