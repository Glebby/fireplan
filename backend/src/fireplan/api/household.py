"""Household settings, members and invitations."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError

from fireplan.auth.deps import AdminUserDep, CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import Household, Invitation, User
from fireplan.repositories.household import InvitationsRepository, UsersRepository
from fireplan.schemas import (
    HouseholdOut,
    HouseholdUpdate,
    InvitationCreate,
    InvitationOut,
    MemberUpdate,
    UserOut,
)

router = APIRouter(tags=["household"])


@router.get("/household")
async def get_household(user: CurrentUserDep, db: DbSession) -> HouseholdOut:
    household = await db.get_one(Household, user.household_id)
    return HouseholdOut.model_validate(household)


@router.patch("/household")
async def update_household(
    body: HouseholdUpdate, user: AdminUserDep, db: DbSession, revalue: RevaluateDep
) -> HouseholdOut:
    household = await db.get_one(Household, user.household_id)
    old_currency = household.base_currency
    for field, value in body.model_dump(exclude_unset=True, exclude_none=True).items():
        setattr(household, field, value)
    await db.commit()
    if household.base_currency != old_currency:
        await revalue(user.household_id)  # daily valuations are stored in the base currency
    return HouseholdOut.model_validate(household)


# --- members ------------------------------------------------------------------------


@router.get("/members")
async def list_members(user: CurrentUserDep, db: DbSession) -> list[UserOut]:
    members: Sequence[User] = await UsersRepository(db, user.household_id).list()
    return [UserOut.model_validate(m) for m in members]


@router.patch("/members/{member_id}", responses={404: {}, 409: {}})
async def update_member(
    member_id: uuid.UUID, body: MemberUpdate, user: AdminUserDep, db: DbSession
) -> UserOut:
    repo = UsersRepository(db, user.household_id)
    member = await repo.get(member_id)
    if member is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found")

    if body.role is not None:
        member.role = body.role
    if body.is_active is not None:
        member.is_active = body.is_active
    await db.flush()

    if await repo.count_active_admins() == 0:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "The household needs at least one admin")

    await db.commit()
    return UserOut.model_validate(member)


# --- invitations --------------------------------------------------------------------


@router.get("/invitations")
async def list_invitations(user: AdminUserDep, db: DbSession) -> list[InvitationOut]:
    invitations = await InvitationsRepository(db, user.household_id).list()
    return [InvitationOut.model_validate(i) for i in invitations]


@router.post("/invitations", status_code=status.HTTP_201_CREATED, responses={409: {}})
async def create_invitation(
    body: InvitationCreate, user: AdminUserDep, db: DbSession
) -> InvitationOut:
    email = body.email.lower()
    users = UsersRepository(db, user.household_id)
    if any(m.email == email for m in await users.list()):
        raise HTTPException(status.HTTP_409_CONFLICT, "Already a member")

    repo = InvitationsRepository(db, user.household_id)
    try:
        invitation = await repo.add(Invitation(email=email, invited_by_id=user.id))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Already invited") from exc
    return InvitationOut.model_validate(invitation)


@router.delete(
    "/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: {}}
)
async def delete_invitation(
    invitation_id: uuid.UUID, user: AdminUserDep, db: DbSession
) -> Response:
    repo = InvitationsRepository(db, user.household_id)
    invitation = await repo.get(invitation_id)
    if invitation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found")
    await repo.delete(invitation)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
