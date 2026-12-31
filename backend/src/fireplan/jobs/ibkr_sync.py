"""IBKR Flex Web Service sync (issue #13, ADR 0008): fetch the provider's Flex Query statement
and stage it into each account with a matching IBKR account ID, exactly as an upload would be.

A batch is committed automatically when every row resolves, except that:
- error rows the user already skipped (error rows of a committed IBKR batch in the account)
  don't count;
- new rows that were in an import the user undid or discarded hold the batch for review.
Otherwise it stays staged as a sync batch, with a note saying why, and later syncs add their
statements to it. A statement with nothing new leaves no batch behind.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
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
from fireplan.portfolio.importing import MAX_ROWS, ImportFileError, ImportSource
from fireplan.repositories.portfolio import (
    AccountsRepository,
    ImportBatchesRepository,
    InstrumentLookupsRepository,
    ProvidersRepository,
    SyncHoldsRepository,
)
from fireplan.schemas import ImportOptions
from fireplan.security.crypto import SecretBox

_SOURCE = ImportSource.IBKR.value

UNRESOLVED = (
    "Some rows have errors or unmapped instruments. Map the instruments (an error row can be "
    "skipped) and commit."
)
ALREADY_RUNNING = "A sync of this provider is already running."


@dataclass
class SyncResult:
    stats: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(
            ("accounts", "committed", "staged", "nothing_new", "transactions"), 0
        )
    )
    errors: list[str] = field(default_factory=list)


def _lock_key(provider_id: uuid.UUID) -> int:
    return int.from_bytes(provider_id.bytes[:8], "big", signed=True)


async def sync_provider(
    services: JobServices, household_id: uuid.UUID, provider_id: uuid.UUID
) -> SyncResult:
    """Raises `flex.FlexError` (a safe message) when nothing could be fetched. One sync per
    provider at a time (the daily job, "Sync now" twice): a second one fails at once."""
    async with services.sessionmaker() as lock:
        # Held until this session's transaction ends, i.e. for the whole sync.
        locked = await lock.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _lock_key(provider_id)}
        )
        if not locked:
            raise flex.FlexError(ALREADY_RUNNING)
        try:
            return await _sync(services, household_id, provider_id)
        finally:
            await lock.rollback()


async def _sync(
    services: JobServices, household_id: uuid.UUID, provider_id: uuid.UUID
) -> SyncResult:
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
        statements = {s.account_id: s for s in ibkr.parse(raw)}
    except ImportFileError as exc:
        raise flex.FlexError(f"IBKR's statement can't be read: {exc}") from exc

    result = SyncResult()
    result.stats["unmatched_statements"] = len(statements.keys() - accounts.keys())
    target = _Target(provider_id, f"ibkr-flex-{services.today():%Y%m%d}.xml", raw)
    for broker_id, account_id in sorted(accounts.items()):
        if broker_id in statements:
            await _sync_account(
                services, household_id, account_id, broker_id, statements[broker_id], target, result
            )
    return result


@dataclass(frozen=True)
class _Target:
    provider_id: uuid.UUID
    filename: str
    raw: bytes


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
    broker_id: str,
    statement: ibkr.Statement,
    target: _Target,
    result: SyncResult,
) -> None:
    async with services.sessionmaker() as db:
        account = await AccountsRepository(db, household_id).get(account_id)
        if (
            account is None
            or account.kind is not AccountKind.LEDGER
            or account.provider_id != target.provider_id
            or account.broker_account_id != broker_id
        ):
            return  # changed since the sync started
        name = account.name
        repo = ImportBatchesRepository(db, household_id)
        try:
            batch = await repo.waiting_sync(account_id)
            if batch is not None:
                full = await _full(repo, batch, len(statement.rows))
                if full:
                    result.errors.append(f"{name}: {full}")
                    return
            else:
                batch = await repo.add(
                    ImportBatch(
                        account_id=account_id,
                        source=_SOURCE,
                        filename=target.filename,
                        status=ImportStatus.STAGED,
                        origin=ImportOrigin.SYNC,
                    )
                )
            await repo.add_file(batch, target.filename, target.raw)
            lookup = await _lookup(db, services, household_id)
            await imports.stage(db, batch, account, ImportOptions(source=ImportSource.IBKR), lookup)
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
        await imports.price_new_instruments(db, batch, services.http)
    result.stats["accounts"] += 1
    async with services.sessionmaker() as db:
        await _commit_if_resolved(db, household_id, batch_id, name, result)


async def _full(repo: ImportBatchesRepository, batch: ImportBatch, adding: int) -> str | None:
    """Why the waiting batch can't take another statement (the import limits), if it can't."""
    files = len(await repo.files(batch.id))
    rows = sum((await repo.counts([batch.id]))[0][batch.id].values())
    if files < imports.MAX_FILES and rows + adding <= MAX_ROWS:
        return None
    return (
        "a synced import is waiting for review and can't take another statement (the limit is "
        f"{imports.MAX_FILES} statements or {MAX_ROWS:,} rows). Commit or discard it so syncing "
        "can continue."
    )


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
        await _keep_staged(db, repo, batch_id, str(exc.detail), result)
        result.errors.append(f"{name}: {exc.detail}")
        return
    rows = await imports.resolve_batch(db, batch)
    skipped = _keys(
        await repo.row_data(
            batch.account_id,
            _SOURCE,
            batch_status=ImportStatus.COMMITTED,
            row_status=ImportRowStatus.ERROR,
        )
    )
    blocking = [
        r
        for r in imports.blocking_rows(rows)
        if not (r.status is ImportRowStatus.ERROR and ibkr.row_key(r.data) in skipped)
    ]
    new = [r for r in rows if r.status is ImportRowStatus.NEW]
    held = await _held(db, repo, batch, new)
    if blocking or held:
        note = UNRESOLVED if blocking else _held_note(held)
        batch.options = {**(batch.options or {}), "sync_note": note}
        await db.commit()
        result.stats["staged"] += 1
        return
    if not new:
        await repo.delete(batch)
        await db.commit()
        result.stats["nothing_new"] += 1
        return
    try:
        created, _ = await imports.add_to_ledger(db, batch, rows)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        note = "The ledger changed while the sync was committing this import: check and commit it."
        await _keep_staged(db, repo, batch_id, note, result)
        result.errors.append(f"{name}: the ledger changed while committing; review the import.")
        return
    result.stats["committed"] += 1
    result.stats["transactions"] += created


async def _held(
    db: AsyncSession, repo: ImportBatchesRepository, batch: ImportBatch, new: list[Any]
) -> int:
    """New rows that were in an import of this account the user undid or discarded."""
    if not new:
        return 0
    undone = await repo.row_data(
        batch.account_id,
        _SOURCE,
        batch_status=ImportStatus.UNDONE,
        row_status=ImportRowStatus.NEW,
        exclude=batch.id,
    )
    keys = _keys(undone) | await SyncHoldsRepository(db, batch.household_id).hashes(
        batch.account_id
    )
    return sum(1 for r in new if ibkr.row_key(r.data) in keys)


def _held_note(held: int) -> str:
    rows = "row was" if held == 1 else "rows were"
    return (
        f"{held} new {rows} in an import of this account you undid or discarded, so the sync "
        "didn't commit them again. Check and commit (or discard) this import."
    )


async def _keep_staged(
    db: AsyncSession,
    repo: ImportBatchesRepository,
    batch_id: uuid.UUID,
    note: str,
    result: SyncResult,
) -> None:
    batch = await repo.get_locked(batch_id)
    if batch is not None and batch.status is ImportStatus.STAGED:
        batch.options = {**(batch.options or {}), "sync_note": note}
        await db.commit()
    result.stats["staged"] += 1


def _keys(rows: Iterable[dict[str, Any]]) -> set[str]:
    return {k for d in rows if (k := ibkr.row_key(d))}
