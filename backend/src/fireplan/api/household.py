"""Household settings, members and invitations; JSON export and import (#43)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, File, HTTPException, Response, UploadFile, status
from sqlalchemy.exc import DataError, IntegrityError

from fireplan.auth.deps import AdminUserDep, CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import Household, Invitation, User
from fireplan.repositories.household import InvitationsRepository, UsersRepository
from fireplan.schemas import (
    HouseholdImportOut,
    HouseholdOut,
    HouseholdUpdate,
    InvitationCreate,
    InvitationOut,
    MemberUpdate,
    UserOut,
)
from fireplan.transfer.export import export_household
from fireplan.transfer.format import HouseholdExportV1
from fireplan.transfer.importer import InvalidFile, NotEmpty, import_household, parse

router = APIRouter(tags=["household"])

# An export is read whole into memory; bigger households are better backed up with pg_dump.
MAX_IMPORT_BYTES = 100 * 1024 * 1024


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


# --- export and import --------------------------------------------------------------


@router.get("/household/export", response_model=HouseholdExportV1, responses={403: {}})
async def export(user: AdminUserDep, db: DbSession) -> Response:
    """All of the household's data as one JSON file (format in ADR 0012), as a download. Leaves
    out logins, invitations, derived data and secrets (IBKR Flex credentials)."""
    now = datetime.now(UTC)
    data = await export_household(db, user.household_id, now)
    filename = f"fireplan-household-{now.date().isoformat()}.json"
    return Response(
        content=data.model_dump_json(),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/household/import",
    status_code=status.HTTP_201_CREATED,
    responses={403: {}, 409: {}, 413: {}, 422: {}},
    max_body_size=MAX_IMPORT_BYTES + 1024 * 1024,
)
async def import_(
    user: AdminUserDep,
    db: DbSession,
    revalue: RevaluateDep,
    file: Annotated[UploadFile, File(description="A household export (JSON), max 100 MB")],
) -> HouseholdImportOut:
    """Fills this household from an export. Only into an empty household (no people, accounts,
    instruments, transactions, imports or scenarios): never merged. The whole file is checked
    first and written in one transaction; the household's settings are taken from the file."""
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "The file is larger than 100 MB")
    try:
        data = parse(raw)
        summary = await import_household(db, user.household_id, data)
        await db.commit()
    except InvalidFile as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except NotEmpty as exc:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This household already has data. Import into a new, empty household.",
        ) from exc
    except (IntegrityError, DataError) as exc:
        await db.rollback()
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The file contradicts itself (for example two accounts with the same broker account "
            "ID, or two prices for one day).",
        ) from exc
    await revalue(user.household_id)
    return HouseholdImportOut(**summary.__dict__)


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
