import logging
from typing import Literal

import psycopg
from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from spur.api import access, cases, guide, overview, questions, runs, views
from spur.api.passwords import TooBusy
from spur.api.protect import Guard, invalid_input
from spur.db.connection import connect
from spur.settings import Settings

logger = logging.getLogger("spur.api")
HELP = Settings().api_docs
app = FastAPI(
    title="Spur",
    description="Multi-Agent AML Investigation Platform",
    docs_url="/docs" if HELP else None,
    redoc_url=None,
    openapi_url="/openapi.json" if HELP else None,
)
app.add_middleware(Guard, private=True)
app.add_exception_handler(RequestValidationError, invalid_input)  # type: ignore[arg-type]
app.include_router(access.router)
app.include_router(cases.router)
app.include_router(questions.router)
app.include_router(guide.router)
app.include_router(views.router)
app.include_router(runs.router)
app.include_router(overview.router)


class Health(BaseModel):
    status: Literal["ok", "unavailable"]
    message: str


@app.exception_handler(TooBusy)
def too_busy(_: Request, __: TooBusy) -> JSONResponse:
    return JSONResponse(
        {"detail": "Many people are signing in right now. Try again in a moment."},
        status.HTTP_503_SERVICE_UNAVAILABLE,
    )


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(request: Request, error: psycopg.OperationalError) -> JSONResponse:
    logger.error("Database problem during %s %s", request.method, request.url.path, exc_info=error)
    return JSONResponse(
        {"detail": "The database cannot be reached. Try again in a moment."},
        status.HTTP_503_SERVICE_UNAVAILABLE,
    )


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
