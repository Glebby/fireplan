"""What job implementations need: settings, a DB sessionmaker and an HTTP client."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from fireplan.auth.service import utcnow
from fireplan.config import Settings
from fireplan.models import JobRun, JobStatus
from fireplan.portfolio.market_data import describe

log = structlog.get_logger("fireplan.jobs")


@dataclass
class JobServices:
    settings: Settings
    sessionmaker: async_sessionmaker[AsyncSession]
    http: httpx.AsyncClient
    today_override: date | None = None  # tests pin "today"

    def today(self) -> date:
        return self.today_override or date.today()


def make_http_client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(30.0), transport=transport)


class RunRecorder:
    def __init__(self) -> None:
        self.stats: dict[str, Any] = {}
        self.error: str | None = None

    def fail(self, message: str) -> None:
        """Mark the run failed without raising (e.g. partial provider failures)."""
        self.error = message[:300]


@asynccontextmanager
async def recorded_run(
    services: JobServices, task: str, household_id: uuid.UUID | None
) -> AsyncIterator[RunRecorder]:
    """Writes a job_runs row (running -> succeeded/failed). Never stores amounts."""
    async with services.sessionmaker() as db:
        run = JobRun(household_id=household_id, task=task, status=JobStatus.RUNNING)
        db.add(run)
        await db.commit()
        run_id = run.id

    recorder = RunRecorder()
    error: str | None = None
    try:
        yield recorder
    except Exception as exc:
        error = describe(exc)
        log.error("job_failed", task=task, error=type(exc).__name__)
        raise
    finally:
        async with services.sessionmaker() as db:
            row = await db.get_one(JobRun, run_id)
            final_error = error or recorder.error
            row.status = JobStatus.FAILED if final_error else JobStatus.SUCCEEDED
            row.error = final_error
            row.stats = recorder.stats
            row.finished_at = utcnow()
            await db.commit()
        log.info("job_finished", task=task, status=row.status.value)
