FROM ghcr.io/astral-sh/uv:0.10.7 AS uv
FROM python:3.12-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONPATH=/app/backend PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project --no-cache
COPY backend/spur backend/spur
RUN useradd --no-create-home spur
USER spur
CMD ["uvicorn", "spur.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
