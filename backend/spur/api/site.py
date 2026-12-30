"""The website and the API at one address: pages at /, and the API below /api."""

import os
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import RequestResponseEndpoint

from spur.api.main import app as api

FILES = Path(os.environ.get("SPUR_WEB_FILES", "frontend/dist"))
HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}
app = FastAPI(title="Spur website", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/api", api)
app.mount("/assets", StaticFiles(directory=FILES / "assets", check_dir=False), name="assets")


@app.middleware("http")
async def add_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Let the pages load only our own files. The API docs need outside files, so they differ."""
    response = await call_next(request)
    if not request.url.path.startswith("/api"):
        response.headers.update(HEADERS)
        if not request.url.path.startswith("/assets"):
            response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/{path:path}", response_model=None)
def page(path: str) -> Response:
    """Every address opens the same page, which then shows the right screen."""
    if path == "favicon.svg" and (FILES / path).is_file():
        return FileResponse(FILES / path)
    if not (FILES / "index.html").is_file():
        text = "The website is not built yet. Run npm run build in the frontend folder."
        return JSONResponse({"detail": text}, 503)
    return FileResponse(FILES / "index.html")
