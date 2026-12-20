from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from fireplan.db import DbSession
from fireplan.schemas import Status

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> Status:
    """Liveness: the process is up."""
    return Status(status="ok")


@router.get("/readyz", responses={503: {"description": "Database unavailable"}})
async def readyz(db: DbSession) -> Status:
    """Readiness: the database is reachable."""
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    return Status(status="ok")
