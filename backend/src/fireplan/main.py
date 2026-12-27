"""ASGI app factory. Run with: ``uvicorn fireplan.main:create_app --factory``."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import fireplan_engine
import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.middleware.sessions import SessionMiddleware

from fireplan import __version__
from fireplan.api import api_router
from fireplan.api import imports as imports_api
from fireplan.auth.csrf import CsrfHeaderMiddleware
from fireplan.auth.oidc import build_oauth
from fireplan.body_limit import BodySizeLimitMiddleware
from fireplan.config import Settings, get_settings
from fireplan.db import create_engine, create_sessionmaker
from fireplan.jobs.queue import JobQueue, ProcrastinateQueue
from fireplan.logging_config import RequestLogMiddleware, configure_logging
from fireplan.planner.runner import PlannerRunner
from fireplan.portfolio.importing import MAX_BYTES
from fireplan.schema_version import schema_status
from fireplan.security.crypto import derive_key

logger = logging.getLogger(__name__)


def _warm_planner() -> None:
    try:
        fireplan_engine.warm_up()
    except Exception:  # the first solve compiles instead; never take the app down
        logger.exception("planner warm-up failed")


async def _check_schema(engine: AsyncEngine) -> None:
    """Log loudly when the database isn't migrated to the code's latest revision."""
    try:
        async with engine.connect() as conn:
            schema = await schema_status(conn)
    except Exception:
        logger.warning("schema check skipped: database unavailable")
        return
    if not schema.up_to_date:
        logger.error("schema out of date: %s", schema.message())


def create_app(
    settings: Settings | None = None,
    *,
    job_queue: JobQueue | None = None,
    http_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """`http_transport` replaces the network for outbound calls made while serving requests
    (online instrument lookups); tests pass a mock."""
    settings = settings or get_settings()
    configure_logging(settings)

    engine = create_engine(settings.database_url)
    queue: JobQueue = job_queue or ProcrastinateQueue(settings)
    http = httpx.AsyncClient(timeout=httpx.Timeout(5.0), transport=http_transport)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # Compile (or load from cache) the planner kernel without delaying start-up.
        threading.Thread(target=_warm_planner, name="planner-warm-up", daemon=True).start()
        await _check_schema(engine)
        yield
        if isinstance(queue, ProcrastinateQueue):
            queue.close()
        await http.aclose()
        await engine.dispose()

    app = FastAPI(
        title="fireplan API",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    oauth, providers = build_oauth(settings)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = create_sessionmaker(engine)
    app.state.job_queue = queue
    app.state.http = http
    app.state.oauth = oauth
    app.state.oidc_providers = providers
    app.state.planner = PlannerRunner()

    # Middleware: the last added runs first.
    # Import uploads: up to MAX_FILES files of MAX_BYTES each, plus form overhead.
    app.add_middleware(
        BodySizeLimitMiddleware,
        path_prefix="/api/imports",
        max_bytes=imports_api.MAX_FILES * MAX_BYTES + 1024 * 1024,
    )
    app.add_middleware(CsrfHeaderMiddleware)
    # Short-lived signed cookie holding OIDC state/PKCE verifier during the login round-trip only.
    app.add_middleware(
        SessionMiddleware,
        secret_key=derive_key(settings.secret_key.get_secret_value(), "oidc-state").hex(),
        session_cookie="fireplan_oidc",
        max_age=600,
        same_site="lax",
        https_only=settings.cookie_secure,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Authorization", "X-Fireplan-Client"],
        )
    app.add_middleware(RequestLogMiddleware)

    app.include_router(api_router, prefix="/api")
    return app
