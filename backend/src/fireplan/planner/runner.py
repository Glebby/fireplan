"""Runs engine solves off the event loop (decision 30).

- Solves run in worker threads (`anyio.to_thread`), at most `max_concurrency` at a time.
- Requests on the same (household, channel) supersede each other: a solve still waiting for
  a slot when a newer request arrives on its channel is dropped (`Superseded`).
- Warm `PlanSolver`s are kept in a small LRU keyed by household and plan fingerprint, so a
  dragged slider reuses the engine's caches, draws and warm-start hints.
"""

from __future__ import annotations

import dataclasses
import hashlib
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

import anyio
import anyio.to_thread
import structlog
from fireplan_engine import PlanInput, PlanSolver, SolveResult

log = structlog.get_logger(__name__)


class Superseded(Exception):
    """A newer solve request arrived on the same channel before this one could start."""


@dataclass
class _Entry:
    solver: PlanSolver
    lock: threading.Lock


def plan_fingerprint(plan: PlanInput) -> str:
    """Stable key for a plan (everything but n_paths, which the solver handles itself), so
    draft and full solves of the same plan share one warm solver."""
    plan = dataclasses.replace(plan, settings=dataclasses.replace(plan.settings, n_paths=0))
    return hashlib.sha256(repr(plan).encode()).hexdigest()


class PlannerRunner:
    def __init__(self, max_concurrency: int = 2, cache_size: int = 8) -> None:
        self._limiter = anyio.CapacityLimiter(max_concurrency)
        self._cache: OrderedDict[tuple[uuid.UUID, str], _Entry] = OrderedDict()
        self._cache_size = cache_size
        self._cache_lock = threading.Lock()
        self._tickets: dict[tuple[uuid.UUID, str], int] = {}

    def _entry(self, household_id: uuid.UUID, plan: PlanInput) -> _Entry:
        key = (household_id, plan_fingerprint(plan))
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is not None:
                self._cache.move_to_end(key)
                return entry
        entry = _Entry(PlanSolver(plan), threading.Lock())
        with self._cache_lock:
            self._cache[key] = entry
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return entry

    async def solve(
        self,
        household_id: uuid.UUID,
        plan: PlanInput,
        *,
        mode: str,
        retirement_age_years: float | None,
        monthly_spend: float | None,
        n_paths: int,
        sensitivities: bool,
        channel: str | None = None,
    ) -> tuple[SolveResult, int]:
        """Returns the result and the wall time in milliseconds."""
        key = (household_id, channel) if channel else None
        ticket = 0
        if key is not None:
            ticket = self._tickets.get(key, 0) + 1
            self._tickets[key] = ticket
        async with self._limiter:
            if key is not None and self._tickets.get(key) != ticket:
                raise Superseded

            def work() -> tuple[SolveResult, int]:
                started = time.perf_counter()
                entry = self._entry(household_id, plan)
                with entry.lock:
                    result = entry.solver.solve(
                        mode,
                        retirement_age_years=retirement_age_years,
                        monthly_spend=monthly_spend,
                        n_paths=n_paths,
                        sensitivities=sensitivities,
                    )
                return result, round((time.perf_counter() - started) * 1000)

            result, elapsed = await anyio.to_thread.run_sync(work)
        # Timing and shape only: never amounts (AGENTS.md).
        log.info("planner.solve", mode=mode, n_paths=n_paths, elapsed_ms=elapsed)
        return result, elapsed
