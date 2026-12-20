"""ASGI app factory. Run with: ``uvicorn fireplan.main:create_app --factory``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware

from fireplan import __version__
from fireplan.api import api_router
from fireplan.auth.csrf import CsrfHeaderMiddleware
from fireplan.auth.oidc import build_oauth
from fireplan.config import Settings, get_settings
from fireplan.db import create_engine, create_sessionmaker
from fireplan.logging_config import RequestLogMiddleware, configure_logging
from fireplan.security.crypto import derive_key


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    engine = create_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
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
    app.state.oauth = oauth
    app.state.oidc_providers = providers

    # Middleware: the last added runs first.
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
