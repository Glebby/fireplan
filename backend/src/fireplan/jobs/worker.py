"""`fireplan worker`: runs Procrastinate jobs and the daily market-data refresh."""

from __future__ import annotations

import asyncio
import sys

import procrastinate
import structlog

from fireplan.config import Settings
from fireplan.db import create_engine, create_sessionmaker
from fireplan.jobs.queue import NAMESPACE, libpq_url
from fireplan.jobs.services import JobServices, make_http_client
from fireplan.jobs.tasks import blueprint
from fireplan.logging_config import configure_logging

log = structlog.get_logger("fireplan.worker")


def build_worker_app(settings: Settings) -> procrastinate.App:
    app = procrastinate.App(
        connector=procrastinate.PsycopgConnector(conninfo=libpq_url(settings.database_url))
    )
    app.add_tasks_from(blueprint, namespace=NAMESPACE)
    if settings.daily_refresh_cron.strip():
        app.periodic(cron=settings.daily_refresh_cron, periodic_id="daily", tzinfo="Europe/London")(
            app.tasks[f"{NAMESPACE}:daily"]
        )
    return app


async def run_worker(settings: Settings) -> None:
    configure_logging(settings)
    engine = create_engine(settings.database_url)
    app = build_worker_app(settings)
    async with make_http_client() as http:
        services = JobServices(settings, create_sessionmaker(engine), http)
        try:
            async with app.open_async():
                log.info("worker_started")
                await app.run_worker_async(
                    additional_context={"services": services},
                    concurrency=2,
                    delete_jobs="successful",
                )
        finally:
            await engine.dispose()


def main(settings: Settings) -> None:
    if sys.platform == "win32":
        # psycopg's async mode needs a selector event loop on Windows.
        asyncio.run(run_worker(settings), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(run_worker(settings))
