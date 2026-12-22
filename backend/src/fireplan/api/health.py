from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from fireplan.db import DbSession
from fireplan.schema_version import schema_status
from fireplan.schemas import Status

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> Status:
    """Liveness: the process is up."""
    return Status(status="ok")


@router.get(
    "/readyz",
    responses={503: {"description": "Database unavailable or its schema is out of date"}},
)
async def readyz(db: DbSession) -> Status:
    """Readiness: the database is reachable and migrated to the code's latest revision."""
    try:
        await db.execute(text("SELECT 1"))
        schema = await schema_status(db)
    except Exception as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable") from exc
    if not schema.up_to_date:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, schema.message())
    return Status(status="ok")
