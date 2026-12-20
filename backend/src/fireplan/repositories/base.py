"""Household-scoped data access (ADR 0005).

Route handlers must use these repositories for household-owned tables. Every query they issue
is filtered by the caller's household id; objects from another household are simply not found.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, ClassVar, Protocol

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped


class HouseholdOwned(Protocol):
    id: Mapped[uuid.UUID]
    household_id: Mapped[uuid.UUID]


class HouseholdScopedRepository[ModelT: HouseholdOwned]:
    model: ClassVar[type[Any]]
    default_order: ClassVar[tuple[Any, ...]] = ()

    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    def select(self) -> Select[ModelT]:
        return select(self.model).where(self.model.household_id == self.household_id)

    async def list(self) -> Sequence[ModelT]:
        result = await self.db.scalars(self.select().order_by(*self.default_order))
        return result.all()

    async def get(self, obj_id: uuid.UUID) -> ModelT | None:
        obj: ModelT | None = await self.db.scalar(self.select().where(self.model.id == obj_id))
        return obj

    async def add(self, obj: ModelT) -> ModelT:
        obj.household_id = self.household_id  # type: ignore[assignment]
        self.db.add(obj)
        await self.db.flush()
        return obj

    async def delete(self, obj: ModelT) -> None:
        if obj.household_id != self.household_id:
            raise PermissionError("object belongs to another household")
        await self.db.delete(obj)
        await self.db.flush()
