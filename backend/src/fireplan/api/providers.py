"""Providers: the platforms, brokers, banks and pension providers that hold accounts (ADR 0008).
IBKR providers can hold Flex Web Service credentials for the scheduled sync (issue #13)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError

from fireplan.api.instruments import HttpDep
from fireplan.auth.deps import AdminUserDep, CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import JobQueueDep
from fireplan.models import Provider, ProviderIntegration
from fireplan.portfolio import flex
from fireplan.portfolio.providers import BUILTIN
from fireplan.repositories.portfolio import ProvidersRepository
from fireplan.schemas import (
    BuiltinProviderOut,
    ProviderCreate,
    ProviderCredentialsIn,
    ProviderOut,
    ProviderUpdate,
    Status,
)
from fireplan.security.crypto import SecretBox

router = APIRouter(tags=["providers"])

_EXISTS = "A provider with that name exists"
_IN_USE = "Accounts are held with this provider; move them first"
_NOT_IBKR = "Only Interactive Brokers providers have Flex credentials"
_NO_CREDENTIALS = "Save the Flex token and query ID first"
_422 = status.HTTP_422_UNPROCESSABLE_CONTENT


def _box(request: Request) -> SecretBox:
    return SecretBox(request.app.state.settings.secret_key.get_secret_value())


def _out(provider: Provider, counts: dict[uuid.UUID, int]) -> ProviderOut:
    return ProviderOut(
        id=provider.id,
        name=provider.name,
        integration=provider.integration,
        accounts=counts.get(provider.id, 0),
        has_credentials=provider.credentials_encrypted is not None,
    )


async def _get_or_404(repo: ProvidersRepository, provider_id: uuid.UUID) -> Provider:
    provider = await repo.get(provider_id)
    if provider is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Provider not found")
    return provider


async def _get_ibkr(repo: ProvidersRepository, provider_id: uuid.UUID) -> Provider:
    provider = await _get_or_404(repo, provider_id)
    if provider.integration is not ProviderIntegration.IBKR:
        raise HTTPException(_422, _NOT_IBKR)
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


@router.patch("/providers/{provider_id}", responses={403: {}, 404: {}, 409: {}})
async def update_provider(
    provider_id: uuid.UUID, body: ProviderUpdate, user: CurrentUserDep, db: DbSession
) -> ProviderOut:
    """Changing the integration away from IBKR deletes its Flex credentials, so only admins
    may do that while they're saved."""
    repo = ProvidersRepository(db, user.household_id)
    provider = await _get_or_404(repo, provider_id)
    if body.name is not None:
        await _check_name_free(repo, body.name, provider.id)
        provider.name = body.name
    if body.integration is not None:
        if body.integration is not ProviderIntegration.IBKR and provider.credentials_encrypted:
            if not user.is_admin:
                raise HTTPException(
                    status.HTTP_403_FORBIDDEN,
                    "This provider has a Flex token: only an admin can change its integration",
                )
            provider.credentials_encrypted = None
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


# --- IBKR Flex Web Service ------------------------------------------------------------


@router.put("/providers/{provider_id}/credentials", responses={403: {}, 404: {}, 422: {}})
async def set_credentials(
    provider_id: uuid.UUID,
    body: ProviderCredentialsIn,
    user: AdminUserDep,
    db: DbSession,
    request: Request,
) -> ProviderOut:
    """Saves the Flex Web Service token and query ID (admins), encrypted. They're never returned."""
    repo = ProvidersRepository(db, user.household_id)
    provider = await _get_ibkr(repo, provider_id)
    sealed = flex.Credentials(token=body.token, query_id=body.query_id).seal(_box(request))
    provider.credentials_encrypted = sealed
    await db.commit()
    await db.refresh(provider)
    return _out(provider, await repo.account_counts())


@router.delete(
    "/providers/{provider_id}/credentials",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={403: {}, 404: {}, 422: {}},
)
async def clear_credentials(provider_id: uuid.UUID, user: AdminUserDep, db: DbSession) -> Response:
    """Deletes the saved Flex credentials (admins), which stops the scheduled sync."""
    repo = ProvidersRepository(db, user.household_id)
    provider = await _get_ibkr(repo, provider_id)
    provider.credentials_encrypted = None
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/providers/{provider_id}/credentials/test", responses={404: {}, 409: {}, 422: {}})
async def test_credentials(
    provider_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    request: Request,
    http: HttpDep,
) -> Status:
    """Asks IBKR to generate the query's statement (the first step of a sync), which checks the
    token and query ID. 409 with IBKR's reason when it refuses."""
    provider = await _get_ibkr(ProvidersRepository(db, user.household_id), provider_id)
    if provider.credentials_encrypted is None:
        raise HTTPException(_422, _NO_CREDENTIALS)
    try:
        credentials = flex.Credentials.unseal(_box(request), provider.credentials_encrypted)
        await flex.send_request(
            http,
            token=credentials.token,
            query_id=credentials.query_id,
            retry_delays=(),
            http_timeout=flex.TEST_TIMEOUT,
        )
    except flex.FlexError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Status(status="ok")


@router.post(
    "/providers/{provider_id}/sync",
    status_code=status.HTTP_202_ACCEPTED,
    responses={404: {}, 422: {}},
)
async def sync_provider(
    provider_id: uuid.UUID, user: CurrentUserDep, db: DbSession, queue: JobQueueDep
) -> Status:
    """Queues a Flex sync of this provider now ("ibkr_sync" in the job runs)."""
    provider = await _get_ibkr(ProvidersRepository(db, user.household_id), provider_id)
    if provider.credentials_encrypted is None:
        raise HTTPException(_422, _NO_CREDENTIALS)
    await queue.defer(
        "ibkr_sync",
        lock=f"ibkr_sync:{provider.id}",
        household_id=str(user.household_id),
        provider_id=str(provider.id),
    )
    return Status(status="queued")
