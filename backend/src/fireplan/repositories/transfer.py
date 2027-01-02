"""All of one household's data at once, for the JSON export and import (#43, ADR 0005).

Reads are filtered by the household id; inserts set it. The tables without a `household_id`
(`account_tags`, `instrument_allocations`) are read through their household-owned parents and
written only for objects this import just created.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, insert, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from fireplan.models import (
    Account,
    AccountValuation,
    Household,
    ImportBatch,
    ImportFile,
    ImportRow,
    Instrument,
    InstrumentAllocation,
    InstrumentSymbol,
    Person,
    Price,
    Provider,
    Scenario,
    SyncHold,
    Tag,
    Transaction,
    account_tags,
)

# Rows in any of these make a household "not empty" (an import is refused).
DATA_MODELS: tuple[Any, ...] = (
    Person,
    Tag,
    Provider,
    Account,
    AccountValuation,
    Instrument,
    InstrumentSymbol,
    Price,
    Transaction,
    ImportBatch,
    ImportFile,
    ImportRow,
    SyncHold,
    Scenario,
)


@dataclass(frozen=True)
class HouseholdData:
    household: Household
    people: Sequence[Person]
    tags: Sequence[Tag]
    providers: Sequence[Provider]
    accounts: Sequence[Account]  # with `tags` loaded
    valuations: Sequence[AccountValuation]
    sync_holds: Sequence[SyncHold]
    instruments: Sequence[Instrument]  # with `symbols` and `allocation` loaded
    prices: Sequence[Price]
    transactions: Sequence[Transaction]
    batches: Sequence[ImportBatch]
    files: Sequence[ImportFile]  # with `raw` loaded
    rows: Sequence[ImportRow]
    scenarios: Sequence[Scenario]


class HouseholdDataRepository:
    def __init__(self, db: AsyncSession, household_id: uuid.UUID) -> None:
        self.db = db
        self.household_id = household_id

    async def _all[M](self, model: type[M], *options: Any) -> Sequence[M]:
        stmt = select(model).where(model.household_id == self.household_id)  # type: ignore[attr-defined]
        return (await self.db.scalars(stmt.options(*options))).all()

    async def lock(self) -> Household:
        """The household row, locked until the transaction ends (one import at a time)."""
        household = await self.db.scalar(
            select(Household).where(Household.id == self.household_id).with_for_update()
        )
        assert household is not None
        return household

    async def is_empty(self) -> bool:
        for model in DATA_MODELS:
            found = await self.db.scalar(
                select(exists().where(model.household_id == self.household_id))
            )
            if found:
                return False
        return True

    async def read(self) -> HouseholdData:
        return HouseholdData(
            household=await self.db.get_one(Household, self.household_id),
            people=await self._all(Person),
            tags=await self._all(Tag),
            providers=await self._all(Provider),
            accounts=await self._all(Account),
            valuations=await self._all(AccountValuation),
            sync_holds=await self._all(SyncHold),
            instruments=await self._all(Instrument),
            prices=await self._all(Price),
            transactions=await self._all(Transaction),
            batches=await self._all(ImportBatch),
            files=await self._all(ImportFile, undefer(ImportFile.raw)),
            rows=await self._all(ImportRow),
            scenarios=await self._all(Scenario),
        )

    async def insert(self, model: Any, rows: list[dict[str, Any]]) -> None:
        """Bulk-inserts household-owned rows (their `household_id` is set here)."""
        if rows:
            await self.db.execute(
                insert(model), [{**r, "household_id": self.household_id} for r in rows]
            )

    async def insert_account_tags(self, links: list[dict[str, Any]]) -> None:
        if links:
            await self.db.execute(insert(account_tags), links)

    async def insert_allocations(self, rows: list[dict[str, Any]]) -> None:
        if rows:
            await self.db.execute(insert(InstrumentAllocation), rows)
