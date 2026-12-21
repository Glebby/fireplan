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

# Compile the planner's Numba kernel into its on-disk cache now (~20 s), so containers start
# with it ready. If the host CPU differs, Numba recompiles once at start-up into the same dir.
ENV NUMBA_CACHE_DIR=/app/.numba-cache
RUN /app/.venv/bin/python -c "import fireplan_engine; fireplan_engine.warm_up()"

FROM python:3.13-slim
RUN useradd --system --uid 10001 --home-dir /app fireplan
COPY --from=build /app/.venv /app/.venv
# Must stay writable by the app user: Numba refuses to import cached kernels without a
# writable cache location.
COPY --from=build --chown=fireplan:fireplan /app/.numba-cache /app/.numba-cache
ENV PATH="/app/.venv/bin:$PATH" \
    NUMBA_CACHE_DIR=/app/.numba-cache \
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
