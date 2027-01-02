"""Builds the household export file (format.py) from the database."""

from __future__ import annotations

import base64
import uuid
from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.models import AccountValuation, ImportFile, ImportRow, Price, Transaction
from fireplan.repositories.transfer import HouseholdDataRepository
from fireplan.transfer.format import (
    FORMAT,
    FORMAT_VERSION,
    AccountV1,
    AllocationV1,
    HouseholdExportV1,
    HouseholdV1,
    ImportBatchV1,
    ImportFileV1,
    ImportRowV1,
    InstrumentV1,
    PersonV1,
    PriceV1,
    ProviderV1,
    ScenarioV1,
    SymbolV1,
    TagV1,
    TransactionV1,
    ValuationV1,
)


def _dec(value: Decimal | None) -> Decimal:
    return value if value is not None else Decimal(0)


async def export_household(
    db: AsyncSession, household_id: uuid.UUID, now: datetime
) -> HouseholdExportV1:
    d = await HouseholdDataRepository(db, household_id).read()

    valuations: dict[uuid.UUID, list[AccountValuation]] = defaultdict(list)
    for v in d.valuations:
        valuations[v.account_id].append(v)
    holds: dict[uuid.UUID, list[str]] = defaultdict(list)
    for h in d.sync_holds:
        holds[h.account_id].append(h.key_hash)
    prices: dict[uuid.UUID, list[Price]] = defaultdict(list)
    for p in d.prices:
        prices[p.instrument_id].append(p)
    files: dict[uuid.UUID, list[ImportFile]] = defaultdict(list)
    for f in d.files:
        files[f.batch_id].append(f)
    rows: dict[uuid.UUID, list[ImportRow]] = defaultdict(list)
    for r in d.rows:
        rows[r.batch_id].append(r)

    tag_names = {t.id: t.name for t in d.tags}
    accounts = sorted(d.accounts, key=lambda a: (a.name, a.wrapper.value, a.created_at))
    account_order = {a.id: i for i, a in enumerate(accounts)}
    instruments = sorted(d.instruments, key=lambda i: (i.name, i.currency, i.isin or ""))
    instrument_order = {i.id: n for n, i in enumerate(instruments)}

    def tx_key(t: Transaction) -> tuple[object, ...]:
        return (
            account_order[t.account_id],
            t.trade_date,
            t.execution_order if t.execution_order is not None else -1,
            t.type.value,
            instrument_order.get(t.instrument_id, -1) if t.instrument_id else -1,
            _dec(t.quantity),
            t.amount,
            t.currency,
            t.external_id or "",
            t.description or "",
            t.created_at,
        )

    return HouseholdExportV1(
        format=FORMAT,
        format_version=FORMAT_VERSION,
        exported_at=now,
        household=HouseholdV1(
            name=d.household.name,
            base_currency=d.household.base_currency,
            jurisdiction=d.household.jurisdiction,
            instrument_lookup_enabled=d.household.instrument_lookup_enabled,
        ),
        people=[
            PersonV1(
                id=p.id,
                name=p.name,
                date_of_birth=p.date_of_birth,
                tax_region=p.tax_region,
                is_primary=p.is_primary,
                created_at=p.created_at,
            )
            for p in sorted(d.people, key=lambda p: (not p.is_primary, p.name, p.date_of_birth))
        ],
        tags=[TagV1(id=t.id, name=t.name) for t in sorted(d.tags, key=lambda t: t.name)],
        providers=[
            ProviderV1(id=p.id, name=p.name, integration=p.integration, created_at=p.created_at)
            for p in sorted(d.providers, key=lambda p: p.name.lower())
        ],
        accounts=[
            AccountV1(
                id=a.id,
                name=a.name,
                wrapper=a.wrapper,
                kind=a.kind,
                provider_id=a.provider_id,
                broker_account_id=a.broker_account_id,
                currency=a.currency,
                owner_person_id=a.owner_person_id,
                include_in_planner=a.include_in_planner,
                tag_ids=sorted((t.id for t in a.tags), key=lambda i: tag_names[i]),
                valuations=[
                    ValuationV1(
                        valuation_date=v.valuation_date,
                        value=v.value,
                        note=v.note,
                        created_at=v.created_at,
                    )
                    for v in sorted(valuations[a.id], key=lambda v: v.valuation_date)
                ],
                sync_holds=sorted(holds[a.id]),
                created_at=a.created_at,
            )
            for a in accounts
        ],
        instruments=[
            InstrumentV1(
                id=i.id,
                name=i.name,
                isin=i.isin,
                kind=i.kind,
                currency=i.currency,
                price_source=i.price_source,
                coupon_rate=i.coupon_rate,
                maturity_date=i.maturity_date,
                allocation_guessed=i.allocation_guessed,
                symbols=[
                    SymbolV1(source=s.source, symbol=s.symbol)
                    for s in sorted(i.symbols, key=lambda s: (s.source.value, s.symbol))
                ],
                allocation=[
                    AllocationV1(asset_class=x.asset_class, weight=x.weight)
                    for x in sorted(i.allocation, key=lambda x: x.asset_class.value)
                ],
                prices=[
                    PriceV1(price_date=p.price_date, close=p.close, source=p.source)
                    for p in sorted(prices[i.id], key=lambda p: p.price_date)
                ],
                created_at=i.created_at,
            )
            for i in instruments
        ],
        import_batches=[
            ImportBatchV1(
                id=b.id,
                account_id=b.account_id,
                source=b.source,
                filename=b.filename,
                options=b.options,
                status=b.status,
                origin=b.origin,
                created_at=b.created_at,
                committed_at=b.committed_at,
                undone_at=b.undone_at,
                files=[
                    ImportFileV1(
                        id=f.id,
                        position=f.position,
                        filename=f.filename,
                        content_base64=base64.b64encode(f.raw).decode("ascii"),
                    )
                    for f in sorted(files[b.id], key=lambda f: f.position)
                ],
                rows=[
                    ImportRowV1(
                        id=r.id,
                        file_id=r.file_id,
                        row_number=r.row_number,
                        file_row=r.file_row,
                        data=r.data,
                        status=r.status,
                        message=r.message,
                        instrument_id=r.instrument_id,
                    )
                    for r in sorted(rows[b.id], key=lambda r: r.row_number)
                ],
            )
            for b in sorted(
                d.batches, key=lambda b: (b.created_at, account_order[b.account_id], b.filename)
            )
        ],
        transactions=[
            TransactionV1(
                id=t.id,
                account_id=t.account_id,
                type=t.type,
                trade_date=t.trade_date,
                instrument_id=t.instrument_id,
                quantity=t.quantity,
                price=t.price,
                amount=t.amount,
                currency=t.currency,
                book_cost=t.book_cost,
                description=t.description,
                external_id=t.external_id,
                link_id=t.link_id,
                execution_order=t.execution_order,
                import_batch_id=t.import_batch_id,
                created_at=t.created_at,
            )
            for t in sorted(d.transactions, key=tx_key)
        ],
        scenarios=[
            ScenarioV1(
                id=s.id,
                name=s.name,
                is_default=s.is_default,
                params=s.params,
                snapshot=s.snapshot,
                snapshot_at=s.snapshot_at,
                created_at=s.created_at,
            )
            for s in sorted(d.scenarios, key=lambda s: (not s.is_default, s.name, s.created_at))
        ],
    )
