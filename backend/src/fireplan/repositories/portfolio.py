from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import Select, delete, func, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from fireplan.models import (
    Account,
    AccountValuation,
    DailyValuation,
    ImportBatch,
    ImportFile,
    ImportOrigin,
    ImportRow,
    ImportRowStatus,
    ImportStatus,
    Instrument,
    InstrumentLookup,
    InstrumentSymbol,
    JobRun,
    Price,
    Provider,
    ProviderIntegration,
    SymbolSource,
    SyncHold,
    Tag,
    Transaction,
)
from fireplan.repositories.base import HouseholdScopedRepository

_LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL: FOR UPDATE NOWAIT found the row locked


class BatchBusy(Exception):
    """Another transaction has the import batch locked."""


class TagsRepository(HouseholdScopedRepository[Tag]):
    model = Tag
    default_order: ClassVar = (Tag.name,)

    async def get_many(self, ids: Iterable[uuid.UUID]) -> list[Tag] | None:
        """All requested tags, or None if any id is unknown (or belongs to another household)."""
        wanted = set(ids)
        if not wanted:
            return []
        tags = list(await self.db.scalars(self.select().where(Tag.id.in_(wanted))))
        return tags if len(tags) == len(wanted) else None


class ProvidersRepository(HouseholdScopedRepository[Provider]):
    model = Provider
    default_order: ClassVar = (func.lower(Provider.name),)

    async def get_by_name(self, name: str) -> Provider | None:
        # Both sides lowered by PostgreSQL, so the check agrees with the unique index.
        stmt = self.select().where(func.lower(Provider.name) == func.lower(name))
        obj: Provider | None = await self.db.scalar(stmt)
        return obj

    async def with_credentials(self, integration: ProviderIntegration) -> list[uuid.UUID]:
        stmt = select(Provider.id).where(
            Provider.household_id == self.household_id,
            Provider.integration == integration,
            Provider.credentials_encrypted.is_not(None),
        )
        return list(await self.db.scalars(stmt))

    async def account_counts(self) -> dict[uuid.UUID, int]:
        stmt = (
            select(Account.provider_id, func.count())
            .where(Account.household_id == self.household_id, Account.provider_id.is_not(None))
            .group_by(Account.provider_id)
        )
        return {pid: int(n) for pid, n in (await self.db.execute(stmt)).all() if pid}


class AccountsRepository(HouseholdScopedRepository[Account]):
    model = Account
    default_order: ClassVar = (Account.name,)

    async def count_owned_by(self, person_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Account)
            .where(Account.household_id == self.household_id, Account.owner_person_id == person_id)
        )
        return int(await self.db.scalar(stmt) or 0)

    async def get_by_broker_account_id(self, broker_account_id: str) -> Account | None:
        stmt = self.select().where(Account.broker_account_id == broker_account_id)
        obj: Account | None = await self.db.scalar(stmt)
        return obj


class InstrumentsRepository(HouseholdScopedRepository[Instrument]):
    model = Instrument
    default_order: ClassVar = (Instrument.name,)

    async def get_by_isin(self, isin: str, currency: str | None = None) -> Sequence[Instrument]:
        stmt = self.select().where(Instrument.isin == isin)
        if currency:
            stmt = stmt.where(Instrument.currency == currency)
        return (await self.db.scalars(stmt)).all()

    async def get_by_symbol(self, source: SymbolSource, symbol: str) -> Instrument | None:
        stmt = self.select().where(
            Instrument.id.in_(
                select(InstrumentSymbol.instrument_id).where(
                    InstrumentSymbol.household_id == self.household_id,
                    InstrumentSymbol.source == source,
                    InstrumentSymbol.symbol == symbol,
                )
            )
        )
        obj: Instrument | None = await self.db.scalar(stmt)
        return obj

    async def is_used(self, instrument_id: uuid.UUID) -> bool:
        stmt = select(
            select(Transaction.id)
            .where(
                Transaction.household_id == self.household_id,
                Transaction.instrument_id == instrument_id,
            )
            .exists()
        )
        return bool(await self.db.scalar(stmt))


class TransactionsRepository(HouseholdScopedRepository[Transaction]):
    model = Transaction
    default_order: ClassVar = (Transaction.trade_date.desc(), Transaction.created_at.desc())

    def for_account(self, account_id: uuid.UUID) -> Select[Transaction]:
        return self.select().where(Transaction.account_id == account_id)

    async def list_for_account(
        self, account_id: uuid.UUID, *, limit: int | None = None, offset: int = 0
    ) -> Sequence[Transaction]:
        stmt = self.for_account(account_id).order_by(*self.default_order).offset(offset)
        if limit is not None:
            stmt = stmt.limit(limit)
        return (await self.db.scalars(stmt)).all()

    async def count_for_account(self, account_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(Transaction)
            .where(
                Transaction.household_id == self.household_id,
                Transaction.account_id == account_id,
            )
        )
        return int(await self.db.scalar(stmt) or 0)

    async def all_for_accounts(self, account_ids: Iterable[uuid.UUID]) -> Sequence[Transaction]:
        stmt = (
            self.select()
            .where(Transaction.account_id.in_(list(account_ids)))
            .order_by(Transaction.trade_date, Transaction.created_at)
        )
        return (await self.db.scalars(stmt)).all()

    async def linked(self, link_id: uuid.UUID) -> Sequence[Transaction]:
        return (await self.db.scalars(self.select().where(Transaction.link_id == link_id))).all()

    async def dedupe_counts(self, account_id: uuid.UUID) -> dict[str, int]:
        stmt = (
            select(Transaction.dedupe_hash, func.count())
            .where(
                Transaction.household_id == self.household_id,
                Transaction.account_id == account_id,
            )
            .group_by(Transaction.dedupe_hash)
        )
        return {h: int(n) for h, n in (await self.db.execute(stmt)).all()}

    async def external_ids(self, account_id: uuid.UUID) -> set[str]:
        stmt = select(Transaction.external_id).where(
            Transaction.household_id == self.household_id,
            Transaction.account_id == account_id,
            Transaction.external_id.is_not(None),
        )
        return {e for e in await self.db.scalars(stmt) if e is not None}

    async def delete_batch(self, batch_id: uuid.UUID) -> int:
        result = await self.db.execute(
            delete(Transaction).where(
                Transaction.household_id == self.household_id,
                Transaction.import_batch_id == batch_id,
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


class ValuationsRepository(HouseholdScopedRepository[AccountValuation]):
    model = AccountValuation
    default_order: ClassVar = (AccountValuation.valuation_date.desc(),)

    async def list_for_account(self, account_id: uuid.UUID) -> Sequence[AccountValuation]:
        stmt = (
            self.select()
            .where(AccountValuation.account_id == account_id)
            .order_by(*self.default_order)
        )
        return (await self.db.scalars(stmt)).all()

    async def all_for_accounts(
        self, account_ids: Iterable[uuid.UUID]
    ) -> Sequence[AccountValuation]:
        stmt = (
            self.select()
            .where(AccountValuation.account_id.in_(list(account_ids)))
            .order_by(AccountValuation.valuation_date)
        )
        return (await self.db.scalars(stmt)).all()

    async def count_for_account(self, account_id: uuid.UUID) -> int:
        stmt = (
            select(func.count())
            .select_from(AccountValuation)
            .where(
                AccountValuation.household_id == self.household_id,
                AccountValuation.account_id == account_id,
            )
        )
        return int(await self.db.scalar(stmt) or 0)


class PricesRepository:
    """Prices are keyed by (instrument, date); scoped by household like everything else."""

    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    def select(self) -> Select[Price]:
        return select(Price).where(Price.household_id == self.household_id)

    async def list_for_instrument(
        self, instrument_id: uuid.UUID, *, since: date | None = None, limit: int | None = None
    ) -> Sequence[Price]:
        stmt = (
            self.select()
            .where(Price.instrument_id == instrument_id)
            .order_by(Price.price_date.desc())
        )
        if since:
            stmt = stmt.where(Price.price_date >= since)
        if limit:
            stmt = stmt.limit(limit)
        return (await self.db.scalars(stmt)).all()

    async def all_for_instruments(
        self, instrument_ids: Iterable[uuid.UUID], *, until: date | None = None
    ) -> Sequence[Price]:
        stmt = (
            self.select()
            .where(Price.instrument_id.in_(list(instrument_ids)))
            .order_by(Price.instrument_id, Price.price_date)
        )
        if until:
            stmt = stmt.where(Price.price_date <= until)
        return (await self.db.scalars(stmt)).all()

    async def latest_dates(self) -> dict[uuid.UUID, date]:
        stmt = (
            select(Price.instrument_id, func.max(Price.price_date))
            .where(Price.household_id == self.household_id)
            .group_by(Price.instrument_id)
        )
        return {i: d for i, d in (await self.db.execute(stmt)).all()}

    async def get(self, instrument_id: uuid.UUID, price_date: date) -> Price | None:
        obj: Price | None = await self.db.scalar(
            self.select().where(
                Price.instrument_id == instrument_id, Price.price_date == price_date
            )
        )
        return obj

    async def add(self, price: Price) -> Price:
        price.household_id = self.household_id
        self.db.add(price)
        await self.db.flush()
        return price

    async def delete(self, price: Price) -> None:
        if price.household_id != self.household_id:
            raise PermissionError("object belongs to another household")
        await self.db.delete(price)
        await self.db.flush()


class ImportBatchesRepository(HouseholdScopedRepository[ImportBatch]):
    model = ImportBatch
    default_order: ClassVar = (ImportBatch.created_at.desc(),)

    async def get_locked(self, batch_id: uuid.UUID, *, nowait: bool = False) -> ImportBatch | None:
        """The batch, its row locked until the transaction ends (FOR NO KEY UPDATE, which
        doesn't block inserting its files and rows) and re-read, or None if it's gone. With
        `nowait`, raises `BatchBusy` instead of waiting for another transaction's lock (the
        session must then be rolled back)."""
        stmt = (
            self.select()
            .where(ImportBatch.id == batch_id)
            .with_for_update(key_share=True, nowait=nowait)
            .execution_options(populate_existing=True)
        )
        try:
            batch: ImportBatch | None = await self.db.scalar(stmt)
        except OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == _LOCK_NOT_AVAILABLE:
                raise BatchBusy from exc
            raise
        return batch

    async def lock_for_account(self, account_id: uuid.UUID) -> None:
        """Locks the account's batches (before the account is deleted), so an import being
        committed or edited finishes first: imports lock a batch, then its account."""
        stmt = (
            select(ImportBatch.id)
            .where(ImportBatch.household_id == self.household_id)
            .where(ImportBatch.account_id == account_id)
            .order_by(ImportBatch.id)
            .with_for_update()
        )
        await self.db.execute(stmt)

    async def rows(self, batch_id: uuid.UUID) -> Sequence[ImportRow]:
        stmt = (
            select(ImportRow)
            .where(ImportRow.household_id == self.household_id, ImportRow.batch_id == batch_id)
            .order_by(ImportRow.row_number)
        )
        return (await self.db.scalars(stmt)).all()

    async def files(self, batch_id: uuid.UUID, *, with_raw: bool = False) -> Sequence[ImportFile]:
        """The batch's files in upload order (their bytes only when asked: they're large)."""
        stmt = (
            select(ImportFile)
            .where(ImportFile.household_id == self.household_id, ImportFile.batch_id == batch_id)
            .order_by(ImportFile.position)
        )
        if with_raw:
            stmt = stmt.options(undefer(ImportFile.raw))
        return (await self.db.scalars(stmt)).all()

    async def file(self, batch_id: uuid.UUID, file_id: uuid.UUID) -> ImportFile | None:
        obj: ImportFile | None = await self.db.scalar(
            select(ImportFile)
            .options(undefer(ImportFile.raw))
            .where(
                ImportFile.household_id == self.household_id,
                ImportFile.batch_id == batch_id,
                ImportFile.id == file_id,
            )
        )
        return obj

    async def add_file(self, batch: ImportBatch, filename: str, raw: bytes) -> ImportFile:
        if batch.household_id != self.household_id:
            raise PermissionError("object belongs to another household")
        last = await self.db.scalar(
            select(func.max(ImportFile.position)).where(
                ImportFile.household_id == self.household_id, ImportFile.batch_id == batch.id
            )
        )
        obj = ImportFile(
            household_id=self.household_id,
            batch_id=batch.id,
            position=0 if last is None else last + 1,
            filename=filename,
            raw=raw,
        )
        self.db.add(obj)
        await self.db.flush()
        return obj

    async def delete_file(self, obj: ImportFile) -> None:
        if obj.household_id != self.household_id:
            raise PermissionError("object belongs to another household")
        await self.db.delete(obj)
        await self.db.flush()

    async def clear_rows(self, batch_id: uuid.UUID) -> None:
        await self.db.execute(
            delete(ImportRow).where(
                ImportRow.household_id == self.household_id, ImportRow.batch_id == batch_id
            )
        )

    async def list_for_account(self, account_id: uuid.UUID | None) -> Sequence[ImportBatch]:
        stmt = self.select().order_by(*self.default_order)
        if account_id:
            stmt = stmt.where(ImportBatch.account_id == account_id)
        return (await self.db.scalars(stmt)).all()

    async def waiting_sync(self, account_id: uuid.UUID) -> ImportBatch | None:
        """The account's latest staged sync batch (waiting for review), locked."""
        stmt = (
            self.select()
            .where(
                ImportBatch.account_id == account_id,
                ImportBatch.status == ImportStatus.STAGED,
                ImportBatch.origin == ImportOrigin.SYNC,
            )
            .order_by(ImportBatch.created_at.desc())
            .limit(1)
            .with_for_update(key_share=True)
        )
        batch: ImportBatch | None = await self.db.scalar(stmt)
        return batch

    async def row_data(
        self,
        account_id: uuid.UUID,
        source: str,
        *,
        batch_status: ImportStatus,
        row_statuses: Iterable[ImportRowStatus],
        exclude: uuid.UUID | None = None,
    ) -> list[Any]:
        """Data of the account's rows with `row_statuses` in its `batch_status` batches of
        `source` (e.g. error rows of committed batches: rows the user chose to skip)."""
        stmt = (
            select(ImportRow.data)
            .join(ImportBatch, ImportBatch.id == ImportRow.batch_id)
            .where(
                ImportRow.household_id == self.household_id,
                ImportBatch.household_id == self.household_id,
                ImportBatch.account_id == account_id,
                ImportBatch.source == source,
                ImportBatch.status == batch_status,
                ImportRow.status.in_(list(row_statuses)),
            )
        )
        if exclude is not None:
            stmt = stmt.where(ImportBatch.id != exclude)
        return list(await self.db.scalars(stmt))

    async def counts(
        self, batch_ids: Iterable[uuid.UUID]
    ) -> tuple[dict[uuid.UUID, dict[ImportRowStatus, int]], dict[uuid.UUID, int]]:
        """Row counts per batch and status, and per file, without loading the rows."""
        ids = list(batch_ids)
        per_batch: dict[uuid.UUID, dict[ImportRowStatus, int]] = {i: {} for i in ids}
        per_file: dict[uuid.UUID, int] = {}
        if not ids:
            return per_batch, per_file
        stmt = (
            select(ImportRow.batch_id, ImportRow.file_id, ImportRow.status, func.count())
            .where(ImportRow.household_id == self.household_id, ImportRow.batch_id.in_(ids))
            .group_by(ImportRow.batch_id, ImportRow.file_id, ImportRow.status)
        )
        for batch_id, file_id, row_status, n in (await self.db.execute(stmt)).all():
            statuses = per_batch[batch_id]
            statuses[row_status] = statuses.get(row_status, 0) + int(n)
            per_file[file_id] = per_file.get(file_id, 0) + int(n)
        return per_batch, per_file

    async def drop_rows(self, batch_id: uuid.UUID, statuses: Iterable[ImportRowStatus]) -> int:
        result = await self.db.execute(
            delete(ImportRow).where(
                ImportRow.household_id == self.household_id,
                ImportRow.batch_id == batch_id,
                ImportRow.status.in_(list(statuses)),
            )
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


class SyncHoldsRepository:
    """Rows of discarded sync imports, per account (issue #13)."""

    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    async def add(self, account_id: uuid.UUID, key_hashes: Iterable[str]) -> None:
        hashes = sorted(set(key_hashes))
        # Postgres takes at most 32,767 parameters a statement: 3 a row.
        for start in range(0, len(hashes), 5000):
            values = [
                {"household_id": self.household_id, "account_id": account_id, "key_hash": h}
                for h in hashes[start : start + 5000]
            ]
            await self.db.execute(pg_insert(SyncHold).values(values).on_conflict_do_nothing())

    async def hashes(self, account_id: uuid.UUID) -> set[str]:
        stmt = select(SyncHold.key_hash).where(
            SyncHold.household_id == self.household_id, SyncHold.account_id == account_id
        )
        return set(await self.db.scalars(stmt))


class InstrumentLookupsRepository(HouseholdScopedRepository[InstrumentLookup]):
    """The household's cached online instrument searches (ADR 0009)."""

    model = InstrumentLookup
    default_order: ClassVar = (InstrumentLookup.fetched_at.desc(),)

    async def fresh(self, provider: str, query: str, max_age: timedelta) -> InstrumentLookup | None:
        obj: InstrumentLookup | None = await self.db.scalar(
            self.select().where(
                InstrumentLookup.provider == provider,
                InstrumentLookup.query == query,
                InstrumentLookup.fetched_at > func.now() - max_age,
            )
        )
        return obj

    async def save(self, provider: str, query: str, results: Any) -> None:
        stmt = pg_insert(InstrumentLookup).values(
            id=uuid.uuid4(),
            household_id=self.household_id,
            provider=provider,
            query=query,
            results=results,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[
                InstrumentLookup.household_id,
                InstrumentLookup.provider,
                InstrumentLookup.query,
            ],
            set_={"results": stmt.excluded.results, "fetched_at": func.now()},
        )
        await self.db.execute(stmt)

    async def containing(self, provider: str, symbol: str, max_age: timedelta) -> list[Any]:
        """Results of fresh searches that include a hit with this provider and symbol."""
        stmt = select(InstrumentLookup.results).where(
            InstrumentLookup.household_id == self.household_id,
            InstrumentLookup.provider == provider,
            InstrumentLookup.fetched_at > func.now() - max_age,
            InstrumentLookup.results.contains([{"provider": provider, "symbol": symbol}]),
        )
        return list(await self.db.scalars(stmt))


class JobRunsRepository:
    """Job runs for this household, plus global ones (FX) which carry no household data."""

    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    async def recent(self, limit: int = 50) -> Sequence[JobRun]:
        stmt = (
            select(JobRun)
            .where(or_(JobRun.household_id == self.household_id, JobRun.household_id.is_(None)))
            .order_by(JobRun.started_at.desc())
            .limit(limit)
        )
        return (await self.db.scalars(stmt)).all()


class DailyValuationsRepository:
    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    def select(self) -> Select[DailyValuation]:
        return select(DailyValuation).where(DailyValuation.household_id == self.household_id)

    async def series(
        self,
        *,
        account_ids: Sequence[uuid.UUID] | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> Sequence[DailyValuation]:
        stmt = self.select().order_by(DailyValuation.valuation_date, DailyValuation.account_id)
        if account_ids is not None:
            stmt = stmt.where(DailyValuation.account_id.in_(account_ids))
        if start:
            stmt = stmt.where(DailyValuation.valuation_date >= start)
        if end:
            stmt = stmt.where(DailyValuation.valuation_date <= end)
        return (await self.db.scalars(stmt)).all()

    async def daily_totals(
        self,
        *,
        account_ids: Sequence[uuid.UUID] | None = None,
        start: date | None = None,
        end: date | None = None,
    ) -> list[tuple[date, Decimal, Decimal, bool]]:
        """(day, value, net_contributions, any estimated) summed over the selected accounts,
        aggregated in the database (one row per day rather than per account and day)."""
        stmt = (
            select(
                DailyValuation.valuation_date,
                func.sum(DailyValuation.value),
                func.sum(DailyValuation.net_contributions),
                func.bool_or(DailyValuation.estimated),
            )
            .where(DailyValuation.household_id == self.household_id)
            .group_by(DailyValuation.valuation_date)
            .order_by(DailyValuation.valuation_date)
        )
        if account_ids is not None:
            stmt = stmt.where(DailyValuation.account_id.in_(account_ids))
        if start:
            stmt = stmt.where(DailyValuation.valuation_date >= start)
        if end:
            stmt = stmt.where(DailyValuation.valuation_date <= end)
        return [(d, v, c, bool(e)) for d, v, c, e in (await self.db.execute(stmt)).all()]

    async def currency(self) -> str | None:
        """Currency of the household's materialised rows (its base currency when last built)."""
        return await self.db.scalar(
            select(DailyValuation.currency)
            .where(DailyValuation.household_id == self.household_id)
            .limit(1)
        )

    async def replace(self, rows: Sequence[dict[str, Any]]) -> None:
        """Replaces all of the household's rows (bulk insert; rows are plain column dicts)."""
        await self.db.execute(
            delete(DailyValuation).where(DailyValuation.household_id == self.household_id)
        )
        chunk = 5000
        for start in range(0, len(rows), chunk):
            batch = [{**r, "household_id": self.household_id} for r in rows[start : start + chunk]]
            await self.db.execute(insert(DailyValuation), batch)
