"""The API for the end-to-end tests (`pnpm e2e`; Playwright starts and stops it).

Each start gives the tests a known state: the e2e database (created if missing) gets a fresh
schema from the real migrations and the fictional demo household. The configuration is built
here, never read from `.env` or `FIREPLAN_*` variables (the developer's real settings), and
outbound HTTP calls made while serving requests fail as if offline, so no test touches the
real internet.
No worker runs: queued jobs (prices, FX, revaluations) just wait in the e2e database.

Environment: FIREPLAN_E2E_DATABASE_URL, FIREPLAN_E2E_API_PORT, FIREPLAN_E2E_APP_ORIGIN (all
with defaults matching `e2e/support/env.ts`).
"""

from __future__ import annotations

import asyncio
import os
import sys

import httpx
import uvicorn
from alembic import command
from fireplan.cli import _alembic_config
from fireplan.config import Settings
from fireplan.db import create_engine, create_sessionmaker
from fireplan.demo import seed_demo
from fireplan.main import create_app
from fireplan.security.passwords import hash_password
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

DATABASE_URL = os.environ.get(
    "FIREPLAN_E2E_DATABASE_URL",
    "postgresql+asyncpg://fireplan:fireplan@127.0.0.1:5432/fireplan_e2e",
)
PORT = int(os.environ.get("FIREPLAN_E2E_API_PORT", "8010"))
APP_ORIGIN = os.environ.get("FIREPLAN_E2E_APP_ORIGIN", "http://127.0.0.1:8090")

# Fictional test-only credentials; the same values are in `e2e/support/env.ts`.
ADMIN_EMAIL = "demo@example.com"
ADMIN_PASSWORD = "e2e-password-not-a-secret"  # noqa: S105


class OfflineTransport(httpx.AsyncBaseTransport):
    """Every outbound request fails like a network error (the app treats lookups and price
    priming as best effort)."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("outbound network is disabled in the e2e tests", request=request)


def _refuse(name: object) -> None:
    sys.exit(
        f"Refusing to reset database {name!r}: the name must end with '_e2e' and the URL must "
        "have no query parameters."
    )


async def reset_database() -> None:
    url = make_url(DATABASE_URL)
    name = url.database or ""
    # This drops every table: refuse anything that isn't clearly an e2e database. Query
    # parameters could name another database for the driver, so none are accepted.
    if not name.endswith("_e2e") or url.query:
        _refuse(name)  # never the query string: it may hold credentials

    admin = create_async_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": name}
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await admin.dispose()

    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as conn:
            # The database actually connected to (proxies, aliases), checked before the drop.
            current = await conn.scalar(text("SELECT current_database()"))
            if not str(current).endswith("_e2e"):
                _refuse(current)
            await conn.execute(text("DROP SCHEMA public CASCADE"))
            await conn.execute(text("CREATE SCHEMA public"))
    finally:
        await engine.dispose()


async def seed() -> None:
    engine = create_engine(DATABASE_URL)
    try:
        async with create_sessionmaker(engine)() as db:
            await seed_demo(db, email=ADMIN_EMAIL)
            await db.commit()
    finally:
        await engine.dispose()


def main() -> None:
    # Settings fills any field not given below from FIREPLAN_* variables. Drop them, so a
    # developer's shell (OIDC providers, API keys, allowed emails) can't leak into the e2e API.
    for key in list(os.environ):
        if key.startswith("FIREPLAN_") and not key.startswith("FIREPLAN_E2E_"):
            del os.environ[key]

    asyncio.run(reset_database())
    # Alembic's config interpolates `%` (e.g. in a percent-encoded password).
    command.upgrade(_alembic_config(DATABASE_URL.replace("%", "%%")), "head")
    asyncio.run(seed())

    settings = Settings(
        _env_file=None,
        env="test",
        secret_key=SecretStr("e2e-only-secret-" + "x" * 32),
        database_url=DATABASE_URL,
        public_url=f"http://127.0.0.1:{PORT}",
        frontend_url=APP_ORIGIN,
        cors_origins=[APP_ORIGIN],
        local_admin_email=ADMIN_EMAIL,
        local_admin_password_hash=SecretStr(hash_password(ADMIN_PASSWORD)),
        daily_refresh_cron="",
        log_json=False,
        log_level="WARNING",
    )
    app = create_app(settings, http_transport=OfflineTransport())
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
