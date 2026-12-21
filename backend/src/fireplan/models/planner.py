"""Planner scenarios (M3): named parameter sets run against the live portfolio (ADR 0007)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from fireplan.models.base import Base, CreatedAt, UUIDPrimaryKey


class Scenario(UUIDPrimaryKey, CreatedAt, Base):
    """A named set of planner inputs.

    `params` holds the validated `ScenarioParams` (streams, spending profile, market preset,
    settings) as JSON with money as decimal strings. Pots come from the live portfolio unless
    `snapshot` pins them (`PotOut` list as JSON, taken at `snapshot_at`).
    """

    __tablename__ = "scenarios"
    __table_args__ = (
        Index(
            "uq_scenarios_one_default_per_household",
            "household_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    is_default: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    snapshot: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    snapshot_at: Mapped[datetime | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
