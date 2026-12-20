from __future__ import annotations

import uuid

from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.models import Household, User
from fireplan.schemas import HouseholdOut, MeOut, UserOut

router = APIRouter(tags=["me"])


async def build_me(db: AsyncSession, user_id: uuid.UUID) -> MeOut:
    user, household = (
        await db.execute(
            select(User, Household)
            .join(Household, Household.id == User.household_id)
            .where(User.id == user_id)
        )
    ).one()
    return MeOut(
        user=UserOut.model_validate(user), household=HouseholdOut.model_validate(household)
    )


@router.get("/me")
async def me(user: CurrentUserDep, db: DbSession) -> MeOut:
    return await build_me(db, user.id)
