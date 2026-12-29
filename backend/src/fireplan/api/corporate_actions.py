"""Corporate actions: stock splits, instrument merges and dated conversions."""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, func, select, update

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import (
    AccountKind,
    Instrument,
    InstrumentAllocation,
    InstrumentSymbol,
    Price,
    Transaction,
    TransactionType,
)
from fireplan.portfolio import ledger as rules
from fireplan.portfolio.holdings import replay, units_on
from fireplan.portfolio.service import load_ledger
from fireplan.repositories.portfolio import (
    InstrumentsRepository,
    TransactionsRepository,
)
from fireplan.schemas import (
    ApplySplitIn,
    ApplySplitOut,
    ConversionIn,
    ConversionOut,
    MergeInstrumentIn,
    MergePreviewOut,
    MergeResultOut,
    TransactionOut,
)

router = APIRouter(tags=["corporate-actions"])

ZERO = Decimal(0)
_422 = status.HTTP_422_UNPROCESSABLE_CONTENT


async def _get_instrument(db: DbSession, household_id: uuid.UUID, iid: uuid.UUID) -> Instrument:
    inst = await InstrumentsRepository(db, household_id).get(iid)
    if inst is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Instrument not found")
    return inst


# --- apply split --------------------------------------------------------------------------


@router.post("/instruments/apply-split", responses={404: {}, 422: {}})
async def apply_split(
    body: ApplySplitIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> ApplySplitOut:
    """Apply a stock split (or consolidation) to every ledger account holding the instrument."""
    instrument = await _get_instrument(db, user.household_id, body.instrument_id)
    existing = await db.scalar(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.household_id == user.household_id,
            Transaction.instrument_id == instrument.id,
            Transaction.type == TransactionType.SPLIT,
            Transaction.trade_date == body.effective_date,
        )
    )
    if existing:
        raise HTTPException(_422, "A split for this instrument on that date already exists")
    ledger = await load_ledger(
        db,
        user.household_id,
        until=body.effective_date,
    )
    ratio = Decimal(body.ratio_to) / Decimal(body.ratio_from)
    repo = TransactionsRepository(db, user.household_id)
    created: list[Transaction] = []
    for account in ledger.accounts:
        if account.kind is not AccountKind.LEDGER:
            continue
        held = units_on(ledger.transactions[account.id], instrument.id, body.effective_date)
        if not held:
            continue
        net_change = (held * ratio - held).quantize(Decimal("0.000001"))
        if not net_change:
            continue
        entry = rules.LedgerEntry(
            TransactionType.SPLIT,
            instrument.id,
            net_change,
            ZERO,
        )
        error = rules.validate(entry)
        if error:
            raise HTTPException(_422, f"Account {account.name}: {error}")
        tx = Transaction(
            household_id=user.household_id,
            account_id=account.id,
            type=TransactionType.SPLIT,
            trade_date=body.effective_date,
            instrument_id=instrument.id,
            quantity=net_change,
            amount=ZERO,
            currency=account.currency,
            description=f"Split {body.ratio_to}:{body.ratio_from}",
            dedupe_hash=rules.dedupe_hash(
                account_id=account.id,
                trade_date=body.effective_date,
                tx_type=TransactionType.SPLIT,
                instrument_id=instrument.id,
                quantity=net_change,
                amount=ZERO,
                currency=account.currency,
            ),
        )
        created.append(await repo.add(tx))
    if not created:
        raise HTTPException(_422, "No accounts hold this instrument on that date")
    await db.commit()
    await revalue(user.household_id)
    return ApplySplitOut(transactions=[TransactionOut.model_validate(t) for t in created])


# --- merge instruments --------------------------------------------------------------------


async def _merge_counts(
    db: DbSession, household_id: uuid.UUID, source_id: uuid.UUID, target_id: uuid.UUID
) -> MergePreviewOut:
    tx_count = int(
        await db.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(
                Transaction.household_id == household_id,
                Transaction.instrument_id == source_id,
            )
        )
        or 0
    )
    price_count = int(
        await db.scalar(
            select(func.count())
            .select_from(Price)
            .where(
                Price.household_id == household_id,
                Price.instrument_id == source_id,
            )
        )
        or 0
    )
    symbol_count = int(
        await db.scalar(
            select(func.count())
            .select_from(InstrumentSymbol)
            .where(
                InstrumentSymbol.household_id == household_id,
                InstrumentSymbol.instrument_id == source_id,
            )
        )
        or 0
    )
    return MergePreviewOut(
        source_id=source_id,
        target_id=target_id,
        transactions=tx_count,
        prices=price_count,
        symbols=symbol_count,
    )


@router.get(
    "/instruments/{instrument_id}/merge-preview",
    responses={404: {}, 422: {}},
)
async def merge_preview(
    instrument_id: uuid.UUID,
    target_instrument_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
) -> MergePreviewOut:
    """Preview what merging this instrument into `target_instrument_id` would change."""
    await _get_instrument(db, user.household_id, instrument_id)
    await _get_instrument(db, user.household_id, target_instrument_id)
    if instrument_id == target_instrument_id:
        raise HTTPException(_422, "Source and target must differ")
    return await _merge_counts(db, user.household_id, instrument_id, target_instrument_id)


@router.post(
    "/instruments/{instrument_id}/merge",
    responses={404: {}, 422: {}},
)
async def merge_instrument(
    instrument_id: uuid.UUID,
    body: MergeInstrumentIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> MergeResultOut:
    """Merge this instrument into `target_instrument_id`: repoint transactions, prices and
    symbols, then delete the source instrument."""
    source = await _get_instrument(db, user.household_id, instrument_id)
    target = await _get_instrument(db, user.household_id, body.target_instrument_id)
    if source.id == target.id:
        raise HTTPException(_422, "Source and target must differ")

    hid = user.household_id
    preview = await _merge_counts(db, hid, source.id, target.id)

    # Repoint transactions.
    await db.execute(
        update(Transaction)
        .where(Transaction.household_id == hid, Transaction.instrument_id == source.id)
        .values(instrument_id=target.id)
    )

    # Move prices (drop duplicates where both have a price on the same date).
    existing_dates = set(
        await db.scalars(
            select(Price.price_date).where(
                Price.household_id == hid,
                Price.instrument_id == target.id,
            )
        )
    )
    await db.execute(
        delete(Price).where(
            Price.household_id == hid,
            Price.instrument_id == source.id,
            Price.price_date.in_(existing_dates),
        )
    )
    await db.execute(
        update(Price)
        .where(Price.household_id == hid, Price.instrument_id == source.id)
        .values(instrument_id=target.id)
    )

    # Move symbol mappings (skip duplicates).
    existing_symbols = set(
        await db.execute(
            select(InstrumentSymbol.source, InstrumentSymbol.symbol).where(
                InstrumentSymbol.household_id == hid,
                InstrumentSymbol.instrument_id == target.id,
            )
        )
    )
    for sym in source.symbols:
        if (sym.source, sym.symbol) not in existing_symbols:
            sym.instrument_id = target.id
        else:
            await db.delete(sym)
    await db.flush()

    # Move allocations only if target has none.
    if not target.allocation:
        await db.execute(
            update(InstrumentAllocation)
            .where(InstrumentAllocation.instrument_id == source.id)
            .values(instrument_id=target.id)
        )

    # Delete the now-empty source instrument.
    await db.delete(source)
    await db.commit()
    await revalue(user.household_id)
    return MergeResultOut(merged=preview)


# --- dated conversion ---------------------------------------------------------------------


@router.post("/instruments/convert", responses={404: {}, 422: {}})
async def convert_instrument(
    body: ConversionIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> ConversionOut:
    """Convert all holdings of `source` into `target` at a ratio on a date.  Creates linked
    conversion_out / conversion_in pairs on every account that holds the source instrument."""
    source = await _get_instrument(db, user.household_id, body.source_instrument_id)
    target = await _get_instrument(db, user.household_id, body.target_instrument_id)
    ledger = await load_ledger(
        db,
        user.household_id,
        until=body.effective_date,
    )
    ratio = Decimal(body.ratio_to) / Decimal(body.ratio_from)
    repo = TransactionsRepository(db, user.household_id)
    created: list[Transaction] = []
    for account in ledger.accounts:
        if account.kind is not AccountKind.LEDGER:
            continue
        rows = ledger.transactions[account.id]
        held = units_on(rows, source.id, body.effective_date)
        if not held:
            continue
        # Compute book cost of the source position on the effective date (base currency).
        state = replay(rows, ledger.valuer, until=body.effective_date)
        pos = state.positions.get(source.id)
        cost_base = pos.cost_base if pos else ZERO
        # book_cost on the transaction must be in the account's currency, not base.
        cost_local: Decimal
        if account.currency == ledger.valuer.base:
            cost_local = cost_base
        else:
            converted = ledger.valuer.fx.convert(
                cost_base,
                ledger.valuer.base,
                account.currency,
                body.effective_date,
            )
            if converted is None:
                raise HTTPException(
                    _422,
                    f"Account {account.name}: missing FX rate for {account.currency}",
                )
            cost_local = converted
        new_qty = (held * ratio).quantize(Decimal("0.000001"))
        link = uuid.uuid4()
        for tx_type, inst, qty, book_cost in (
            (TransactionType.CONVERSION_OUT, source, -held, None),
            (TransactionType.CONVERSION_IN, target, new_qty, cost_local),
        ):
            entry = rules.LedgerEntry(tx_type, inst.id, qty, ZERO, book_cost)
            error = rules.validate(entry)
            if error:
                raise HTTPException(_422, f"Account {account.name}: {error}")
            tx = Transaction(
                household_id=user.household_id,
                account_id=account.id,
                type=tx_type,
                trade_date=body.effective_date,
                instrument_id=inst.id,
                quantity=qty,
                amount=ZERO,
                currency=account.currency,
                book_cost=book_cost,
                link_id=link,
                description=(
                    f"Conversion {source.name} \u2192 {target.name}"
                    f" ({body.ratio_to}:{body.ratio_from})"
                ),
                dedupe_hash=rules.dedupe_hash(
                    account_id=account.id,
                    trade_date=body.effective_date,
                    tx_type=tx_type,
                    instrument_id=inst.id,
                    quantity=qty,
                    amount=ZERO,
                    currency=account.currency,
                ),
            )
            created.append(await repo.add(tx))
    if not created:
        raise HTTPException(_422, "No accounts hold the source instrument on that date")
    await db.commit()
    await revalue(user.household_id)
    return ConversionOut(transactions=[TransactionOut.model_validate(t) for t in created])
