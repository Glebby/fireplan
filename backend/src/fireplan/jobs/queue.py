"""Deferring background jobs from the API process.

The worker runs Procrastinate's async connector; the API defers through the *sync* psycopg
connector in a thread, which also works on Windows (psycopg's async mode refuses the default
Proactor event loop) and keeps the API's own database driver (asyncpg) untouched.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

import anyio
import procrastinate
import structlog
from procrastinate.exceptions import AlreadyEnqueued

from fireplan.config import Settings

log = structlog.get_logger("fireplan.jobs")

NAMESPACE = "fireplan"


def libpq_url(database_url: str) -> str:
    """SQLAlchemy URL (postgresql+asyncpg://...) -> libpq conninfo URL (postgresql://...)."""
    scheme, sep, rest = database_url.partition("://")
    return f"{scheme.split('+')[0]}{sep}{rest}"


class JobQueue(Protocol):
    async def defer(self, task: str, *, lock: str | None = None, **kwargs: Any) -> None:
        """Queue `task`. With `lock`, a second job with the same lock is not queued while one
        is still waiting (coalescing repeated triggers)."""


class ProcrastinateQueue:
    def __init__(self, settings: Settings) -> None:
        self._app = procrastinate.App(
            connector=procrastinate.SyncPsycopgConnector(
                conninfo=libpq_url(settings.database_url), min_size=0, max_size=2
            )
        )
        self._opened = False
        self._lock = threading.Lock()

    def _defer_sync(self, task: str, lock: str | None, kwargs: dict[str, Any]) -> None:
        with self._lock:
            if not self._opened:
                self._app.open()
                self._opened = True
        try:
            self._app.configure_task(f"{NAMESPACE}:{task}", queueing_lock=lock).defer(**kwargs)
        except AlreadyEnqueued:
            pass  # an identical job is already waiting; it will see our changes

    async def defer(self, task: str, *, lock: str | None = None, **kwargs: Any) -> None:
        try:
            await anyio.to_thread.run_sync(self._defer_sync, task, lock, kwargs)
        except Exception as exc:
            # The change itself is committed; a missed trigger only delays derived data.
            log.warning("job_defer_failed", task=task, error=type(exc).__name__)

    def close(self) -> None:
        if self._opened:
            self._app.close()
            self._opened = False
