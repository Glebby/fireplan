"""FastAPI dependencies that queue background work after a change is committed."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from fireplan.jobs.queue import JobQueue

Revalue = Callable[[uuid.UUID], Awaitable[None]]


def get_job_queue(request: Request) -> JobQueue:
    queue: JobQueue = request.app.state.job_queue
    return queue


JobQueueDep = Annotated[JobQueue, Depends(get_job_queue)]


def get_revalue(queue: JobQueueDep) -> Revalue:
    async def revalue(household_id: uuid.UUID) -> None:
        await queue.defer("revalue", lock=f"revalue:{household_id}", household_id=str(household_id))

    return revalue


RevaluateDep = Annotated[Revalue, Depends(get_revalue)]


def get_refresh(queue: JobQueueDep) -> Revalue:
    """Queues FX + prices + revaluation (the "Refresh now" job) for a household."""

    async def refresh(household_id: uuid.UUID) -> None:
        household = str(household_id)
        await queue.defer("refresh", lock=f"refresh:{household}", household_id=household)

    return refresh


RefreshDep = Annotated[Revalue, Depends(get_refresh)]
