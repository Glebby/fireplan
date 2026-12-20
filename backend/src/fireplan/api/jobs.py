"""Background job status and manual triggers."""

from __future__ import annotations

from fastapi import APIRouter, Query, status

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import JobQueueDep
from fireplan.repositories.portfolio import JobRunsRepository
from fireplan.schemas import JobRunOut, Status

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/runs")
async def list_job_runs(
    user: CurrentUserDep, db: DbSession, limit: int = Query(default=30, ge=1, le=200)
) -> list[JobRunOut]:
    """Recent runs of this household's jobs, plus the global FX job."""
    runs = await JobRunsRepository(db, user.household_id).recent(limit)
    return [JobRunOut.model_validate(r) for r in runs]


@router.post("/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh_now(user: CurrentUserDep, queue: JobQueueDep) -> Status:
    """Queue an FX + price refresh and revaluation now (the worker runs it)."""
    household = str(user.household_id)
    await queue.defer("refresh", lock=f"refresh:{household}", household_id=household)
    return Status(status="queued")
