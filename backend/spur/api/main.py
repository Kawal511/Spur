import logging
from typing import Literal

import psycopg
from fastapi import FastAPI, Response, status
from pydantic import BaseModel

from spur.db.connection import connect

logger = logging.getLogger("spur.api")
app = FastAPI(title="Spur", description="Multi-Agent AML Investigation Platform")


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    message: str


@app.get("/health", responses={503: {"model": Health}})
def health(response: Response) -> Health:
    """Report whether the API can reach its database, without exposing internal details."""
    try:
        with connect("app") as conn:
            conn.execute("SELECT 1 FROM core.data_loads LIMIT 1")
    except psycopg.Error:
        logger.exception("Health check could not reach the database")
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return Health(
            status="unavailable",
            message="The database cannot be reached. Check that it is running, then try again.",
        )
    return Health(status="ok", message="The API and database are working.")
