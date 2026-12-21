from __future__ import annotations

from typing import ClassVar

from sqlalchemy import update

from fireplan.models import Scenario
from fireplan.repositories.base import HouseholdScopedRepository


class ScenariosRepository(HouseholdScopedRepository[Scenario]):
    model = Scenario
    default_order: ClassVar = (Scenario.is_default.desc(), Scenario.name, Scenario.created_at)

    async def get_default(self) -> Scenario | None:
        obj: Scenario | None = await self.db.scalar(self.select().where(Scenario.is_default))
        return obj

    async def clear_default(self) -> None:
        await self.db.execute(
            update(Scenario)
            .where(Scenario.household_id == self.household_id, Scenario.is_default.is_(True))
            .values(is_default=False)
        )
