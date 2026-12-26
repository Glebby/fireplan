"""Providers: the platforms, brokers, banks and pension providers that hold accounts (ADR 0008)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy.exc import IntegrityError

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.models import Provider
from fireplan.portfolio.providers import BUILTIN
from fireplan.repositories.portfolio import ProvidersRepository
from fireplan.schemas import BuiltinProviderOut, ProviderCreate, ProviderOut, ProviderUpdate

router = APIRouter(tags=["providers"])

_EXISTS = "A provider with that name exists"
_IN_USE = "Accounts are held with this provider; move them first"


def _out(provider: Provider, counts: dict[uuid.UUID, int]) -> ProviderOut:
    return ProviderOut(
        id=provider.id,
        name=provider.name,
        integration=provider.integration,
        accounts=counts.get(provider.id, 0),
    )


async def _get_or_404(repo: ProvidersRepository, provider_id: uuid.UUID) -> Provider:
    provider = await repo.get(provider_id)
    if provider is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Provider not found")
    return provider


async def _check_name_free(
    repo: ProvidersRepository, name: str, provider_id: uuid.UUID | None = None
) -> None:
    existing = await repo.get_by_name(name)
    if existing is not None and existing.id != provider_id:
        raise HTTPException(status.HTTP_409_CONFLICT, _EXISTS)


@router.get("/providers")
async def list_providers(user: CurrentUserDep, db: DbSession) -> list[ProviderOut]:
    repo = ProvidersRepository(db, user.household_id)
    counts = await repo.account_counts()
    return [_out(p, counts) for p in await repo.list()]


@router.get("/providers/builtin")
async def list_builtin_providers(user: CurrentUserDep) -> list[BuiltinProviderOut]:
    """The brokers fireplan has integrations for. Picking one creates the household's provider."""
    return [BuiltinProviderOut(name=b.name, integration=b.integration) for b in BUILTIN]


@router.post("/providers", status_code=status.HTTP_201_CREATED, responses={409: {}})
async def create_provider(body: ProviderCreate, user: CurrentUserDep, db: DbSession) -> ProviderOut:
    repo = ProvidersRepository(db, user.household_id)
    await _check_name_free(repo, body.name)
    try:
        provider = await repo.add(Provider(name=body.name, integration=body.integration))
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _EXISTS) from exc
    return _out(provider, {})


@router.patch("/providers/{provider_id}", responses={404: {}, 409: {}})
async def update_provider(
    provider_id: uuid.UUID, body: ProviderUpdate, user: CurrentUserDep, db: DbSession
) -> ProviderOut:
    repo = ProvidersRepository(db, user.household_id)
    provider = await _get_or_404(repo, provider_id)
    if body.name is not None:
        await _check_name_free(repo, body.name, provider.id)
        provider.name = body.name
    if body.integration is not None:
        provider.integration = body.integration
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _EXISTS) from exc
    await db.refresh(provider)
    return _out(provider, await repo.account_counts())


@router.delete(
    "/providers/{provider_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {}, 409: {}},
)
async def delete_provider(provider_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    """Deletes a provider that no account uses."""
    repo = ProvidersRepository(db, user.household_id)
    provider = await _get_or_404(repo, provider_id)
    if (await repo.account_counts()).get(provider.id):
        raise HTTPException(status.HTTP_409_CONFLICT, _IN_USE)
    try:
        await repo.delete(provider)
        await db.commit()
    except IntegrityError as exc:  # an account was linked to it meanwhile
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _IN_USE) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
