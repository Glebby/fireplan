from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date
from typing import Any

import httpx
import pytest
from alembic import command
from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.auth.service import create_session, resolve_login
from fireplan.cli import _alembic_config
from fireplan.config import Settings
from fireplan.jobs.services import JobServices, make_http_client
from fireplan.jobs.tasks import run_task
from fireplan.main import create_app
from fireplan.models import Household, User, UserRole
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

TEST_DATABASE_URL = os.environ.get(
    "FIREPLAN_TEST_DATABASE_URL",
    "postgresql+asyncpg://fireplan:fireplan@127.0.0.1:5432/fireplan_test",
)

ALICE = "alice@example.com"
BOB = "bob@example.com"


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "test",
        "secret_key": "test-secret-" + "x" * 32,
        "database_url": TEST_DATABASE_URL,
        "public_url": "http://testserver",
        "frontend_url": "http://testserver",
        "allowed_emails": [ALICE, BOB],
        "log_json": False,
        "log_level": "WARNING",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture(scope="session", autouse=True)
async def migrated_database() -> AsyncIterator[None]:
    """Fresh schema built by the real migrations (so migrations are tested too)."""
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    await engine.dispose()
    await asyncio.to_thread(command.upgrade, _alembic_config(TEST_DATABASE_URL), "head")
    yield


@pytest.fixture(autouse=True)
async def clean_tables() -> AsyncIterator[None]:
    yield
    engine = create_async_engine(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE households, fx_rates, job_runs CASCADE"))
    await engine.dispose()


class RecordingQueue:
    """Stands in for Procrastinate: records deferred jobs; `JobRunner` can then run them."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def defer(self, task: str, *, lock: str | None = None, **kwargs: Any) -> None:
        self.calls.append((task, kwargs))

    def tasks(self) -> list[str]:
        return [task for task, _ in self.calls]


def _offline(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("offline (tests)", request=request)


class FakeNetwork:
    """The internet as seen by API requests (online instrument lookups). Offline by default:
    every call fails like a dropped connection. Set `handler` to answer, or call
    `forbid()` to fail the test on any call."""

    def __init__(self) -> None:
        self.handler: Callable[[httpx.Request], httpx.Response] = _offline
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)

    def forbid(self) -> None:
        self.handler = _no_network


AppFactory = Callable[..., FastAPI]


@pytest.fixture
async def app_factory() -> AsyncIterator[AppFactory]:
    apps: list[FastAPI] = []

    def factory(**overrides: Any) -> FastAPI:
        network = FakeNetwork()
        app = create_app(
            make_settings(**overrides),
            job_queue=RecordingQueue(),
            http_transport=httpx.MockTransport(network),
        )
        app.state.network = network
        apps.append(app)
        return app

    yield factory
    for app in apps:
        await app.state.http.aclose()
        await app.state.engine.dispose()


@pytest.fixture
def app(app_factory: AppFactory) -> FastAPI:
    return app_factory()


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"unexpected HTTP request to {request.url.host}")


class JobRunner:
    """Runs jobs inline against the test database, with a mock HTTP transport."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.handler: Callable[[httpx.Request], httpx.Response] = _no_network
        self.today: date | None = None

    @property
    def queue(self) -> RecordingQueue:
        queue: RecordingQueue = self.app.state.job_queue
        return queue

    async def run(self, task: str, **kwargs: Any) -> None:
        async with make_http_client(httpx.MockTransport(self.handler)) as http:
            services = JobServices(
                self.app.state.settings, self.app.state.sessionmaker, http, self.today
            )
            await run_task(services, task, **kwargs)

    async def run_pending(self) -> list[str]:
        """Runs (and clears) everything deferred so far, coalescing identical jobs."""
        pending = list(dict.fromkeys((t, tuple(sorted(k.items()))) for t, k in self.queue.calls))
        self.queue.calls.clear()
        for task, kwargs in pending:
            await self.run(task, **dict(kwargs))
        return [task for task, _ in pending]


@pytest.fixture
def jobs(app: FastAPI) -> JobRunner:
    return JobRunner(app)


@pytest.fixture
def network(app: FastAPI) -> FakeNetwork:
    fake: FakeNetwork = app.state.network
    return fake


def make_client(app: FastAPI, *, csrf_header: bool = True) -> AsyncClient:
    headers = {"X-Fireplan-Client": "tests"} if csrf_header else {}
    return AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver", headers=headers
    )


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with make_client(app) as c:
        yield c


@pytest.fixture
def db(app: FastAPI) -> async_sessionmaker[AsyncSession]:
    sessionmaker: async_sessionmaker[AsyncSession] = app.state.sessionmaker
    return sessionmaker


LoginAs = Callable[..., Awaitable[User]]


async def login_on(
    app: FastAPI, client: AsyncClient, email: str = ALICE, name: str | None = None
) -> User:
    """Logs `client` in to `app` as `email` without going through an OIDC provider."""
    async with app.state.sessionmaker() as session:
        user = await resolve_login(session, app.state.settings, email=email, name=name)
        token = await create_session(session, app.state.settings, user, user_agent="tests")
        await session.commit()
    client.cookies.set(SESSION_COOKIE, token)
    return user


@pytest.fixture
def login_as(app: FastAPI) -> LoginAs:
    async def _login(client: AsyncClient, email: str = ALICE, name: str | None = None) -> User:
        return await login_on(app, client, email, name)

    return _login


async def create_foreign_household(
    sessionmaker: async_sessionmaker[AsyncSession], email: str = "mallory@example.com"
) -> tuple[Household, User, str]:
    """A second household (only possible directly in the DB) with a logged-in admin."""
    async with sessionmaker() as session:
        household = Household(name="Other household")
        session.add(household)
        await session.flush()
        user = User(household_id=household.id, email=email, role=UserRole.ADMIN)
        session.add(user)
        await session.flush()
        token = await create_session(session, make_settings(), user, user_agent="tests")
        await session.commit()
    return household, user, token
