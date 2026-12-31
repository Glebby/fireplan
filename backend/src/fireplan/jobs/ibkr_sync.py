"""IBKR Flex Web Service sync (issue #13, ADR 0008): fetch the provider's Flex Query statement
and stage it into each account with a matching IBKR account ID, exactly as an upload would be.

A batch is committed automatically when every row resolves. Error rows the user already skipped
(error rows of a committed IBKR batch in that account) don't count. Otherwise it stays staged as
a sync batch, flagged for review, and later syncs add their statements to it. A statement with
nothing new is discarded.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.api import imports
from fireplan.jobs.services import JobServices
from fireplan.models import (
    AccountKind,
    Household,
    ImportBatch,
    ImportOrigin,
    ImportRowStatus,
    ImportStatus,
    ProviderIntegration,
)
from fireplan.portfolio import flex
from fireplan.portfolio import lookup as lk
from fireplan.portfolio.brokers import ibkr
from fireplan.portfolio.importing import ImportFileError, ImportSource
from fireplan.repositories.portfolio import (
    AccountsRepository,
    ImportBatchesRepository,
    InstrumentLookupsRepository,
    ProvidersRepository,
)
from fireplan.schemas import ImportOptions
from fireplan.security.crypto import SecretBox

_SOURCE = ImportSource.IBKR.value


@dataclass
class SyncResult:
    stats: dict[str, int] = field(
        default_factory=lambda: {"accounts": 0, "committed": 0, "staged": 0, "transactions": 0}
    )
    errors: list[str] = field(default_factory=list)


def skip_key(data: dict[str, Any]) -> str | None:
    """Identifies an IBKR row across statements: its transaction (or action) ID, else its raw
    attributes."""
    raw = data.get("raw") or {}
    for attr in ("transactionID", "actionID"):
        if raw.get(attr):
            return f"{attr}:{raw[attr]}"
    return "raw:" + json.dumps(raw, sort_keys=True) if raw else None


async def sync_provider(
    services: JobServices,
    household_id: uuid.UUID,
    provider_id: uuid.UUID,
) -> SyncResult:
    """Raises `flex.FlexError` (a safe message) when nothing could be fetched."""
    box = SecretBox(services.settings.secret_key.get_secret_value())
    async with services.sessionmaker() as db:
        provider = await ProvidersRepository(db, household_id).get(provider_id)
        if provider is None or provider.integration is not ProviderIntegration.IBKR:
            raise flex.FlexError("The provider is gone or no longer an IBKR provider.")
        if provider.credentials_encrypted is None:
            raise flex.FlexError("No Flex credentials are saved for this provider.")
        credentials = flex.Credentials.unseal(box, provider.credentials_encrypted)
        accounts = {
            a.broker_account_id: a.id
            for a in await AccountsRepository(db, household_id).list()
            if a.provider_id == provider.id and a.broker_account_id and a.kind is AccountKind.LEDGER
        }
    if not accounts:
        raise flex.FlexError(
            "No account held with this provider has an IBKR account ID: set it on the account."
        )
    raw = await flex.fetch_statement(
        services.http, token=credentials.token, query_id=credentials.query_id
    )
    try:
        statements = ibkr.parse(raw)
    except ImportFileError as exc:
        raise flex.FlexError(f"IBKR's statement can't be read: {exc}") from exc

    result = SyncResult()
    in_file = {s.account_id for s in statements}
    result.stats["unmatched_statements"] = len(in_file - accounts.keys())
    filename = f"ibkr-flex-{services.today():%Y%m%d}.xml"
    for broker_id, account_id in sorted(accounts.items()):
        if broker_id in in_file:
            await _sync_account(services, household_id, account_id, filename, raw, result)
    return result


async def _lookup(db: AsyncSession, services: JobServices, household_id: uuid.UUID) -> lk.Lookup:
    household = await db.get_one(Household, household_id)
    key = services.settings.eodhd_api_key
    return lk.Lookup(
        services.http,
        InstrumentLookupsRepository(db, household_id),
        enabled=household.instrument_lookup_enabled,
        eodhd_api_key=key.get_secret_value() if key else None,
    )


async def _sync_account(
    services: JobServices,
    household_id: uuid.UUID,
    account_id: uuid.UUID,
    filename: str,
    raw: bytes,
    result: SyncResult,
) -> None:
    async with services.sessionmaker() as db:
        account = await AccountsRepository(db, household_id).get(account_id)
        if account is None:
            return
        name = account.name
        repo = ImportBatchesRepository(db, household_id)
        batch = await repo.waiting_sync(account_id)
        if batch is not None and len(await repo.files(batch.id)) >= imports.MAX_FILES:
            result.errors.append(
                f"{name}: a synced import with {imports.MAX_FILES} statements is waiting for "
                "review. Commit or discard it so syncing can continue."
            )
            return
        if batch is None:
            batch = await repo.add(
                ImportBatch(
                    account_id=account_id,
                    source=_SOURCE,
                    filename=filename,
                    status=ImportStatus.STAGED,
                    origin=ImportOrigin.SYNC,
                )
            )
        await repo.add_file(batch, filename, raw)
        try:
            lookup = await _lookup(db, services, household_id)
            await imports._stage(
                db, batch, account, ImportOptions(source=ImportSource.IBKR), lookup
            )
            # Every statement in the file is synced into its own account.
            batch.options = {**(batch.options or {}), "other_accounts": []}
            await db.commit()
        except HTTPException as exc:
            await db.rollback()
            result.errors.append(f"{name}: {exc.detail}")
            return
        except IntegrityError:
            await db.rollback()
            result.errors.append(f"{name}: the account changed while syncing; sync again.")
            return
        batch_id = batch.id
        await imports._price_new_instruments(db, batch, services.http)
    result.stats["accounts"] += 1
    async with services.sessionmaker() as db:
        await _commit_if_resolved(db, household_id, batch_id, name, result)


async def _commit_if_resolved(
    db: AsyncSession,
    household_id: uuid.UUID,
    batch_id: uuid.UUID,
    name: str,
    result: SyncResult,
) -> None:
    repo = ImportBatchesRepository(db, household_id)
    batch = await repo.get_locked(batch_id)
    if batch is None or batch.status is not ImportStatus.STAGED:
        return
    try:
        await imports.check_statement_account(db, batch)
    except HTTPException as exc:
        await db.rollback()
        result.stats["staged"] += 1
        result.errors.append(f"{name}: {exc.detail}")
        return
    rows = await imports._resolve(db, batch)
    skipped = _keys(await repo.committed_error_rows(batch.account_id, _SOURCE))
    blocking = [
        r
        for r in imports.blocking_rows(rows)
        if not (r.status is ImportRowStatus.ERROR and skip_key(r.data) in skipped)
    ]
    if blocking:
        await db.commit()
        result.stats["staged"] += 1
        return
    if not any(r.status is ImportRowStatus.NEW for r in rows):
        await repo.delete(batch)
        await db.commit()
        return
    try:
        created, _ = await imports.add_to_ledger(db, batch, rows)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        result.stats["staged"] += 1
        result.errors.append(f"{name}: the ledger changed while committing; review the import.")
        return
    result.stats["committed"] += 1
    result.stats["transactions"] += created


def _keys(rows: Iterable[dict[str, Any]]) -> set[str]:
    return {k for d in rows if (k := skip_key(d))}
