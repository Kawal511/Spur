"""Decide with fixed rules whether a case needs the team or one agent."""

from typing import Literal

import psycopg

System = Literal["single", "team"]
CLEARLY_LOW = 0.2
CLEARLY_HIGH = 0.8


def choose_system(risk: float, alerts: int) -> tuple[System, str]:
    """A clear score on a single alert is a simple case. Everything else gets the team."""
    if alerts > 1:
        return "team", f"the case has {alerts} alerts that belong together"
    if CLEARLY_LOW <= risk < CLEARLY_HIGH:
        return "team", f"a risk score of {100 * risk:.0f}% is not clear either way"
    return "single", f"it has one alert with a clear risk score of {100 * risk:.0f}%"


def route(conn: psycopg.Connection, case_id: int) -> tuple[System, str]:
    risk, alerts = conn.execute(
        """SELECT risk, (SELECT count(*) FROM ops.case_alerts a WHERE a.case_id = c.case_id)
           FROM ops.cases c WHERE case_id = %s""",
        (case_id,),
    ).fetchone()
    return choose_system(risk, alerts)
