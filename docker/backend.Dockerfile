# syntax=docker/dockerfile:1
# Build context: repository root.

FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first (cached layer), then the workspace packages themselves.
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/
COPY engine/pyproject.toml engine/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package fireplan-backend --no-install-workspace

COPY engine engine
COPY backend backend
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package fireplan-backend --no-editable

FROM python:3.13-slim
RUN useradd --system --uid 10001 --home-dir /app fireplan
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    FIREPLAN_ENV=production \
    FIREPLAN_LOG_JSON=true
WORKDIR /app
USER fireplan
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/healthz')"]
# Migrations run on start; they are idempotent.
CMD ["sh", "-c", "fireplan migrate && exec uvicorn fireplan.main:create_app --factory --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'"]
