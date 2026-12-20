from __future__ import annotations

from typing import ClassVar

from sqlalchemy import func, select, update

from fireplan.models import Invitation, Person, User, UserRole
from fireplan.repositories.base import HouseholdScopedRepository


class PeopleRepository(HouseholdScopedRepository[Person]):
    model = Person
    default_order: ClassVar = (Person.is_primary.desc(), Person.date_of_birth, Person.name)

    async def count(self) -> int:
        stmt = (
            select(func.count()).select_from(Person).where(Person.household_id == self.household_id)
        )
        return int(await self.db.scalar(stmt) or 0)

    async def clear_primary(self) -> None:
        await self.db.execute(
            update(Person)
            .where(Person.household_id == self.household_id, Person.is_primary.is_(True))
            .values(is_primary=False)
        )


class UsersRepository(HouseholdScopedRepository[User]):
    model = User
    default_order: ClassVar = (User.created_at,)

    async def count_active_admins(self) -> int:
        stmt = (
            select(func.count())
            .select_from(User)
            .where(
                User.household_id == self.household_id,
                User.role == UserRole.ADMIN,
                User.is_active.is_(True),
            )
        )
        return int(await self.db.scalar(stmt) or 0)


class InvitationsRepository(HouseholdScopedRepository[Invitation]):
    model = Invitation
    default_order: ClassVar = (Invitation.created_at.desc(),)

    async def get_by_email(self, email: str) -> Invitation | None:
        obj: Invitation | None = await self.db.scalar(
            self.select().where(Invitation.email == email)
        )
        return obj
