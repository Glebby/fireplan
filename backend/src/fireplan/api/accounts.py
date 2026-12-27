"""Accounts (owner, wrapper, provider, tags) and tags. Providers: `api/providers.py`."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import Account, AccountKind, Household, Tag, Wrapper
from fireplan.repositories.household import PeopleRepository
from fireplan.repositories.portfolio import (
    AccountsRepository,
    ImportBatchesRepository,
    ProvidersRepository,
    TagsRepository,
    TransactionsRepository,
    ValuationsRepository,
)
from fireplan.schemas import AccountCreate, AccountOut, AccountUpdate, TagCreate, TagOut

router = APIRouter(tags=["accounts"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Account not found"}}

# Wrappers that usually have no transaction feed: track them with dated valuations.
MANUAL_BY_DEFAULT = frozenset(
    {Wrapper.WORKPLACE_DC, Wrapper.DB_PENSION, Wrapper.CASH, Wrapper.PROPERTY}
)
# The home is excluded from the planner by default; DB pensions are income streams, not pots.
EXCLUDED_FROM_PLANNER_BY_DEFAULT = frozenset({Wrapper.PROPERTY, Wrapper.DB_PENSION})


async def get_account_or_404(repo: AccountsRepository, account_id: uuid.UUID) -> Account:
    account = await repo.get(account_id)
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Account not found")
    return account


async def _check_owner(db: DbSession, household_id: uuid.UUID, person_id: uuid.UUID) -> None:
    if await PeopleRepository(db, household_id).get(person_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown owner")


async def _check_provider(db: DbSession, household_id: uuid.UUID, provider_id: uuid.UUID) -> None:
    if await ProvidersRepository(db, household_id).get(provider_id) is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown provider")


BROKER_ID_TAKEN = "Another account already has that broker account ID"
BROKER_ID_INDEX = "uq_accounts_household_broker_account_id"


async def _check_broker_account_id(
    db: DbSession, household_id: uuid.UUID, value: str, account_id: uuid.UUID | None = None
) -> None:
    other = await AccountsRepository(db, household_id).get_by_broker_account_id(value)
    if other is not None and other.id != account_id:
        raise HTTPException(status.HTTP_409_CONFLICT, BROKER_ID_TAKEN)


@asynccontextmanager
async def _references_still_exist(db: DbSession) -> AsyncIterator[None]:
    """The owner, provider and tags were checked, but another request may delete one before the
    commit: the foreign key then fails. Answer 422 like the checks do, not 500. (A broker
    account ID taken meanwhile is a 409, like its check.)"""
    try:
        yield
    except IntegrityError as exc:
        await db.rollback()
        if BROKER_ID_INDEX in str(exc.orig):
            raise HTTPException(status.HTTP_409_CONFLICT, BROKER_ID_TAKEN) from exc
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Its owner, provider or a tag no longer exists"
        ) from exc


async def _tags(db: DbSession, household_id: uuid.UUID, ids: list[uuid.UUID]) -> list[Tag]:
    tags = await TagsRepository(db, household_id).get_many(ids)
    if tags is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown tag")
    return tags


# --- accounts -----------------------------------------------------------------------------


@router.get("/accounts")
async def list_accounts(user: CurrentUserDep, db: DbSession) -> list[AccountOut]:
    accounts = await AccountsRepository(db, user.household_id).list()
    return [AccountOut.model_validate(a) for a in accounts]


@router.post("/accounts", status_code=status.HTTP_201_CREATED, responses={409: {}, 422: {}})
async def create_account(body: AccountCreate, user: CurrentUserDep, db: DbSession) -> AccountOut:
    if body.owner_person_id is not None:
        await _check_owner(db, user.household_id, body.owner_person_id)
    if body.provider_id is not None:
        await _check_provider(db, user.household_id, body.provider_id)
    if body.broker_account_id is not None:
        await _check_broker_account_id(db, user.household_id, body.broker_account_id)
    tags = await _tags(db, user.household_id, body.tag_ids)
    household = await db.get_one(Household, user.household_id)

    kind = body.kind or (
        AccountKind.MANUAL if body.wrapper in MANUAL_BY_DEFAULT else AccountKind.LEDGER
    )
    include = (
        body.include_in_planner
        if body.include_in_planner is not None
        else body.wrapper not in EXCLUDED_FROM_PLANNER_BY_DEFAULT
    )
    account = Account(
        name=body.name,
        wrapper=body.wrapper,
        kind=kind,
        provider_id=body.provider_id,
        broker_account_id=body.broker_account_id,
        currency=body.currency or household.base_currency,
        owner_person_id=body.owner_person_id,
        include_in_planner=include,
        tags=tags,
    )
    async with _references_still_exist(db):
        await AccountsRepository(db, user.household_id).add(account)
        await db.commit()
    await db.refresh(account, ["provider"])
    return AccountOut.model_validate(account)


@router.get("/accounts/{account_id}", responses=_NOT_FOUND)
async def get_account(account_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> AccountOut:
    account = await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    return AccountOut.model_validate(account)


@router.patch("/accounts/{account_id}", responses={**_NOT_FOUND, 409: {}, 422: {}})
async def update_account(
    account_id: uuid.UUID,
    body: AccountUpdate,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> AccountOut:
    account = await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    changes = body.model_dump(exclude_unset=True)

    if "owner_person_id" in changes and changes["owner_person_id"] is not None:
        await _check_owner(db, user.household_id, changes["owner_person_id"])
    if changes.get("provider_id") is not None:
        await _check_provider(db, user.household_id, changes["provider_id"])
    if changes.get("broker_account_id") is not None:
        await _check_broker_account_id(
            db, user.household_id, changes["broker_account_id"], account.id
        )
    tags = None
    if (tag_ids := changes.pop("tag_ids", None)) is not None:
        tags = await _tags(db, user.household_id, tag_ids)

    # Before any change is pending: the queries below would autoflush it outside the guarded
    # commit (a tag deleted meanwhile would then fail with a 500).
    if (kind := changes.get("kind")) is not None and kind != account.kind:
        # Switching kind would orphan the other kind's data.
        has_data = (
            await TransactionsRepository(db, user.household_id).count_for_account(account.id)
            if account.kind is AccountKind.LEDGER
            else await ValuationsRepository(db, user.household_id).count_for_account(account.id)
        )
        if has_data:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Delete the account's transactions or valuations before changing its kind",
            )

    if tags is not None:
        account.tags = tags
    nullable = {"owner_person_id", "provider_id", "broker_account_id"}
    for field, value in changes.items():
        if value is None and field not in nullable:
            continue
        setattr(account, field, value)
    async with _references_still_exist(db):
        await db.commit()
    await db.refresh(account)
    await db.refresh(account, ["provider", "tags"])
    if "currency" in changes or "kind" in changes:
        await revalue(user.household_id)
    return AccountOut.model_validate(account)


@router.delete(
    "/accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_NOT_FOUND
)
async def delete_account(
    account_id: uuid.UUID, user: CurrentUserDep, db: DbSession, revalue: RevaluateDep
) -> Response:
    """Deletes the account with all its transactions, valuations and imports."""
    repo = AccountsRepository(db, user.household_id)
    account = await get_account_or_404(repo, account_id)
    # Same lock order as imports (batch, then account), so deleting can't deadlock with one.
    await ImportBatchesRepository(db, user.household_id).lock_for_account(account.id)
    await repo.delete(account)
    await db.commit()
    await revalue(user.household_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- tags ---------------------------------------------------------------------------------


@router.get("/tags")
async def list_tags(user: CurrentUserDep, db: DbSession) -> list[TagOut]:
    return [TagOut.model_validate(t) for t in await TagsRepository(db, user.household_id).list()]


@router.post("/tags", status_code=status.HTTP_201_CREATED, responses={409: {}})
async def create_tag(body: TagCreate, user: CurrentUserDep, db: DbSession) -> TagOut:
    try:
        tag = await TagsRepository(db, user.household_id).add(Tag(name=body.name))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A tag with that name exists") from exc
    return TagOut.model_validate(tag)


@router.patch("/tags/{tag_id}", responses={404: {}, 409: {}})
async def rename_tag(
    tag_id: uuid.UUID, body: TagCreate, user: CurrentUserDep, db: DbSession
) -> TagOut:
    tag = await TagsRepository(db, user.household_id).get(tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
    tag.name = body.name
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A tag with that name exists") from exc
    return TagOut.model_validate(tag)


@router.delete("/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: {}})
async def delete_tag(tag_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    repo = TagsRepository(db, user.household_id)
    tag = await repo.get(tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
    await repo.delete(tag)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
