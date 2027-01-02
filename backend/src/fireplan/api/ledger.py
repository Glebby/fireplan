"""Transaction ledger, manual valuations, holdings and portfolio values."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from fireplan.api.accounts import get_account_or_404
from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import (
    Account,
    AccountKind,
    AccountValuation,
    Household,
    JobRun,
    JobStatus,
    Transaction,
    TransactionType,
)
from fireplan.portfolio import ledger as rules
from fireplan.portfolio.breakdown import account_today, allocation, merged_holdings
from fireplan.portfolio.holdings import cash_on, replay
from fireplan.portfolio.income import monthly_income
from fireplan.portfolio.performance import returns_for, totals_by_day
from fireplan.portfolio.service import account_value, load_ledger
from fireplan.repositories.portfolio import (
    AccountsRepository,
    DailyValuationsRepository,
    InstrumentsRepository,
    TransactionsRepository,
    ValuationsRepository,
)
from fireplan.schemas import (
    AccountHoldingsOut,
    AccountSummaryOut,
    AllocationSliceOut,
    CashBalanceIn,
    CashBalanceOut,
    CashBalanceResultOut,
    FxConversionIn,
    HoldingAccountOut,
    HoldingOut,
    IncomeMonthOut,
    ManualHoldingOut,
    MergedCashOut,
    MergedHoldingOut,
    MergedHoldingsOut,
    PeriodReturnOut,
    PortfolioAllocationOut,
    PortfolioIncomeOut,
    PortfolioReturnsOut,
    PortfolioSeriesOut,
    PortfolioSummaryOut,
    SeriesPointOut,
    TransactionIn,
    TransactionOut,
    TransactionPage,
    TransferIn,
    ValuationIn,
    ValuationOut,
)

router = APIRouter(tags=["ledger"])

_422 = status.HTTP_422_UNPROCESSABLE_CONTENT


async def _ledger_account(db: DbSession, household_id: uuid.UUID, account_id: uuid.UUID) -> Account:
    account = await get_account_or_404(AccountsRepository(db, household_id), account_id)
    if account.kind is not AccountKind.LEDGER:
        raise HTTPException(_422, "This is a manual-valuation account; add valuations instead")
    return account


async def _manual_account(db: DbSession, household_id: uuid.UUID, account_id: uuid.UUID) -> Account:
    account = await get_account_or_404(AccountsRepository(db, household_id), account_id)
    if account.kind is not AccountKind.MANUAL:
        raise HTTPException(_422, "Valuations are only for manual accounts; add transactions")
    return account


async def _check_instrument(db: DbSession, household_id: uuid.UUID, iid: uuid.UUID | None) -> None:
    if iid is not None and await InstrumentsRepository(db, household_id).get(iid) is None:
        raise HTTPException(_422, "Unknown instrument")


def _fill(tx: Transaction, account: Account, body: TransactionIn) -> None:
    quantity = body.quantity if body.quantity not in (None, Decimal(0)) else None
    error = rules.validate(
        rules.LedgerEntry(body.type, body.instrument_id, quantity, body.amount, body.book_cost)
    )
    if error:
        raise HTTPException(_422, error)
    tx.account_id = account.id
    tx.type = body.type
    tx.trade_date = body.trade_date
    tx.instrument_id = body.instrument_id
    tx.quantity = quantity
    tx.price = body.price
    tx.amount = body.amount
    tx.currency = body.currency or account.currency
    tx.book_cost = body.book_cost
    tx.description = body.description or None
    tx.external_id = body.external_id or None
    tx.dedupe_hash = rules.dedupe_hash(
        account_id=account.id,
        trade_date=body.trade_date,
        tx_type=body.type,
        instrument_id=body.instrument_id,
        quantity=quantity,
        amount=body.amount,
        currency=tx.currency,
    )


async def _commit_tx(db: DbSession, new: Transaction | None = None) -> None:
    try:
        if new is not None:
            await TransactionsRepository(db, new.household_id).add(new)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A transaction with this external ID already exists"
        ) from exc


# --- transactions -------------------------------------------------------------------------


@router.get("/accounts/{account_id}/transactions", responses={404: {}})
async def list_transactions(
    account_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> TransactionPage:
    await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    repo = TransactionsRepository(db, user.household_id)
    items = await repo.list_for_account(account_id, limit=limit, offset=offset)
    return TransactionPage(
        items=[TransactionOut.model_validate(t) for t in items],
        total=await repo.count_for_account(account_id),
    )


@router.post(
    "/accounts/{account_id}/transactions",
    status_code=status.HTTP_201_CREATED,
    responses={404: {}, 409: {}, 422: {}},
)
async def create_transaction(
    account_id: uuid.UUID,
    body: TransactionIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> TransactionOut:
    account = await _ledger_account(db, user.household_id, account_id)
    await _check_instrument(db, user.household_id, body.instrument_id)
    if body.type in (TransactionType.FX,):
        raise HTTPException(_422, "Record currency conversions with the FX endpoint")
    tx = Transaction(household_id=user.household_id)
    _fill(tx, account, body)
    await _commit_tx(db, tx)
    await revalue(user.household_id)
    return TransactionOut.model_validate(tx)


@router.put("/transactions/{transaction_id}", responses={404: {}, 409: {}, 422: {}})
async def update_transaction(
    transaction_id: uuid.UUID,
    body: TransactionIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> TransactionOut:
    repo = TransactionsRepository(db, user.household_id)
    tx = await repo.get(transaction_id)
    if tx is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transaction not found")
    if tx.link_id is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This is one leg of a linked FX conversion or transfer; delete and re-enter it",
        )
    if body.type is TransactionType.FX:
        raise HTTPException(_422, "Record currency conversions with the FX endpoint")
    account = await _ledger_account(db, user.household_id, tx.account_id)
    await _check_instrument(db, user.household_id, body.instrument_id)
    _fill(tx, account, body)
    await _commit_tx(db)
    await revalue(user.household_id)
    return TransactionOut.model_validate(tx)


@router.delete(
    "/transactions/{transaction_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: {}}
)
async def delete_transaction(
    transaction_id: uuid.UUID, user: CurrentUserDep, db: DbSession, revalue: RevaluateDep
) -> Response:
    """Deletes the transaction and, for linked FX conversions and transfers, its other leg."""
    repo = TransactionsRepository(db, user.household_id)
    tx = await repo.get(transaction_id)
    if tx is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transaction not found")
    legs = await repo.linked(tx.link_id) if tx.link_id else [tx]
    for leg in legs:
        await repo.delete(leg)
    await db.commit()
    await revalue(user.household_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/accounts/{account_id}/fx",
    status_code=status.HTTP_201_CREATED,
    responses={404: {}, 422: {}},
)
async def create_fx_conversion(
    account_id: uuid.UUID,
    body: FxConversionIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> list[TransactionOut]:
    account = await _ledger_account(db, user.household_id, account_id)
    link = uuid.uuid4()
    repo = TransactionsRepository(db, user.household_id)
    legs = []
    for currency, amount in (
        (body.sell_currency, -body.sell_amount),
        (body.buy_currency, body.buy_amount),
    ):
        tx = Transaction(link_id=link)
        _fill(
            tx,
            account,
            TransactionIn(
                type=TransactionType.FX,
                trade_date=body.trade_date,
                amount=amount,
                currency=currency,
                description=body.description,
            ),
        )
        legs.append(await repo.add(tx))
    await db.commit()
    await revalue(user.household_id)
    return [TransactionOut.model_validate(t) for t in legs]


@router.post(
    "/accounts/{account_id}/transfers",
    status_code=status.HTTP_201_CREATED,
    responses={404: {}, 422: {}},
)
async def create_transfer(
    account_id: uuid.UUID,
    body: TransferIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> list[TransactionOut]:
    """Moves cash or units to another ledger account (linked transfer_out / transfer_in)."""
    source = await _ledger_account(db, user.household_id, account_id)
    target = await _ledger_account(db, user.household_id, body.to_account_id)
    if source.id == target.id:
        raise HTTPException(_422, "Choose a different account to transfer to")
    await _check_instrument(db, user.household_id, body.instrument_id)

    link = uuid.uuid4()
    repo = TransactionsRepository(db, user.household_id)
    legs = []
    for account, sign, tx_type in (
        (source, -1, TransactionType.TRANSFER_OUT),
        (target, 1, TransactionType.TRANSFER_IN),
    ):
        if body.amount is not None:
            leg = TransactionIn(
                type=tx_type,
                trade_date=body.trade_date,
                amount=body.amount * sign,
                currency=body.currency or source.currency,
                description=body.description,
            )
        else:
            assert body.quantity is not None
            leg = TransactionIn(
                type=tx_type,
                trade_date=body.trade_date,
                instrument_id=body.instrument_id,
                quantity=body.quantity * sign,
                currency=body.currency or source.currency,
                book_cost=body.book_cost if sign > 0 else None,
                description=body.description,
            )
        tx = Transaction(link_id=link)
        _fill(tx, account, leg)
        legs.append(await repo.add(tx))
    await db.commit()
    await revalue(user.household_id)
    return [TransactionOut.model_validate(t) for t in legs]


@router.post(
    "/accounts/{account_id}/cash-balance",
    responses={404: {}, 422: {}},
)
async def set_cash_balance(
    account_id: uuid.UUID,
    body: CashBalanceIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> CashBalanceResultOut:
    """Reconciles the account's cash to a known balance on a date by adding a `cash_adjustment`
    for the difference. On an account whose cash isn't tracked yet, this starts tracking it from
    that date (ADR 0008)."""
    account = await _ledger_account(db, user.household_id, account_id)
    currency = body.currency or account.currency
    ledger = await load_ledger(
        db, user.household_id, account_ids=[account.id], until=body.balance_date
    )
    previous, already_tracked = cash_on(
        ledger.transactions[account.id], ledger.valuer, currency, body.balance_date
    )
    delta = body.balance - previous
    if delta == 0 and already_tracked:
        return CashBalanceResultOut(previous=previous, adjustment=None)

    tx = Transaction(household_id=user.household_id)
    _fill(
        tx,
        account,
        TransactionIn(
            type=TransactionType.CASH_ADJUSTMENT,
            trade_date=body.balance_date,
            amount=delta.quantize(Decimal("0.000001")),
            currency=currency,
            description=body.description or f"Cash balance set to {body.balance} {currency}",
        ),
    )
    await _commit_tx(db, tx)
    await revalue(user.household_id)
    return CashBalanceResultOut(previous=previous, adjustment=TransactionOut.model_validate(tx))


# --- manual valuations --------------------------------------------------------------------


@router.get("/accounts/{account_id}/valuations", responses={404: {}})
async def list_valuations(
    account_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> list[ValuationOut]:
    await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    vals = await ValuationsRepository(db, user.household_id).list_for_account(account_id)
    return [ValuationOut.model_validate(v) for v in vals]


@router.put("/accounts/{account_id}/valuations", responses={404: {}, 422: {}})
async def put_valuation(
    account_id: uuid.UUID,
    body: ValuationIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> ValuationOut:
    """Sets the account's value on a date (replacing any value already on that date)."""
    account = await _manual_account(db, user.household_id, account_id)
    if body.value < 0:
        raise HTTPException(_422, "A valuation can't be negative")
    repo = ValuationsRepository(db, user.household_id)
    existing = await db.scalar(
        repo.select().where(
            AccountValuation.account_id == account.id,
            AccountValuation.valuation_date == body.valuation_date,
        )
    )
    if existing is None:
        existing = await repo.add(
            AccountValuation(
                account_id=account.id,
                valuation_date=body.valuation_date,
                value=body.value,
                note=body.note or None,
            )
        )
    else:
        existing.value = body.value
        existing.note = body.note or None
    await db.commit()
    await revalue(user.household_id)
    return ValuationOut.model_validate(existing)


@router.delete(
    "/valuations/{valuation_id}", status_code=status.HTTP_204_NO_CONTENT, responses={404: {}}
)
async def delete_valuation(
    valuation_id: uuid.UUID, user: CurrentUserDep, db: DbSession, revalue: RevaluateDep
) -> Response:
    repo = ValuationsRepository(db, user.household_id)
    valuation = await repo.get(valuation_id)
    if valuation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Valuation not found")
    await repo.delete(valuation)
    await db.commit()
    await revalue(user.household_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- holdings & values --------------------------------------------------------------------


@router.get("/accounts/{account_id}/holdings", responses={404: {}})
async def get_holdings(
    account_id: uuid.UUID, user: CurrentUserDep, db: DbSession, as_of: date | None = None
) -> AccountHoldingsOut:
    """Positions and cash derived live from the ledger (or the latest manual valuation)."""
    account = await get_account_or_404(AccountsRepository(db, user.household_id), account_id)
    on = as_of or date.today()
    ledger = await load_ledger(db, user.household_id, account_ids=[account.id], until=on)
    valuer = ledger.valuer
    holdings: list[HoldingOut] = []
    cash: list[CashBalanceOut] = []
    missing: list[str] = []
    cash_from: date | None = None

    if account.kind is AccountKind.LEDGER:
        state = replay(ledger.transactions[account.id], valuer, until=on)
        cash_from = state.cash_from
        for iid, pos in state.positions.items():
            if not pos.quantity:
                continue
            instrument = ledger.instruments[iid]
            quote = valuer.prices.quote(iid, on)
            value = pos.quantity * quote.price if quote else None
            value_base = (
                valuer.to_base(value, instrument.currency, on) if value is not None else None
            )
            if quote is None:
                missing.append(f"No price for {instrument.name}")
            holdings.append(
                HoldingOut(
                    instrument_id=iid,
                    quantity=pos.quantity,
                    currency=instrument.currency,
                    price=quote.price if quote else None,
                    price_date=quote.price_date if quote else None,
                    price_is_trade=bool(quote and quote.estimated),
                    value=value,
                    value_base=value_base,
                    book_cost_base=pos.cost_base,
                )
            )
        for currency, amount in sorted(state.cash.items()):
            if amount:
                cash.append(
                    CashBalanceOut(
                        currency=currency,
                        amount=amount,
                        amount_base=valuer.to_base(amount, currency, on),
                    )
                )
    total = account_value(ledger, account, on)
    missing += [
        f"No exchange rate for {m.split(':', 1)[1]}" for m in total.missing if m.startswith("fx:")
    ]
    holdings.sort(key=lambda h: -(h.value_base or Decimal(0)))
    complete = not missing and all(h.value_base is not None for h in holdings)
    return AccountHoldingsOut(
        account_id=account.id,
        as_of=on,
        base_currency=ledger.base,
        holdings=holdings,
        cash=cash,
        cash_tracked_from=cash_from,
        total_base=total.value if complete and total.value is not None else None,
        missing=sorted(set(missing)),
    )


@router.get("/portfolio/summary")
async def portfolio_summary(user: CurrentUserDep, db: DbSession) -> PortfolioSummaryOut:
    """Current value of every account, in the base currency."""
    today = date.today()
    ledger = await load_ledger(db, user.household_id, until=today)
    accounts = [account_value(ledger, a, today) for a in ledger.accounts]
    last_run = await db.scalar(
        select(func.max(JobRun.finished_at)).where(
            JobRun.household_id == user.household_id,
            JobRun.task == "revalue",
            JobRun.status == JobStatus.SUCCEEDED,
        )
    )
    return PortfolioSummaryOut(
        as_of=today,
        base_currency=ledger.base,
        total_base=sum((a.value or Decimal(0) for a in accounts), Decimal(0)),
        estimated=any(a.estimated for a in accounts),
        accounts=[
            AccountSummaryOut(account_id=a.account_id, value_base=a.value, estimated=a.estimated)
            for a in accounts
        ],
        valuations_updated_at=last_run,
    )


@router.get("/portfolio/series")
async def portfolio_series(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    start: date | None = None,
    end: date | None = None,
) -> PortfolioSeriesOut:
    """Daily total value and net contributions of the selected accounts (all by default),
    from the materialised daily valuations."""
    repo = DailyValuationsRepository(db, user.household_id)
    rows = await repo.daily_totals(account_ids=account_id, start=start, end=end)
    return PortfolioSeriesOut(
        base_currency=await _valuations_currency(db, repo, user.household_id),
        points=[SeriesPointOut(day=d, value=v, net_contributions=c) for d, v, c, _ in rows],
    )


async def _valuations_currency(
    db: DbSession, repo: DailyValuationsRepository, household_id: uuid.UUID
) -> str:
    return (await repo.currency()) or (await db.get_one(Household, household_id)).base_currency


@router.get("/portfolio/allocation")
async def portfolio_allocation(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    include_property: bool = False,
) -> PortfolioAllocationOut:
    """Today's value of the selected accounts (all by default) broken down by asset class,
    wrapper, owner, provider and currency (ADR 0011). Property is left out unless asked for."""
    today = date.today()
    ledger = await load_ledger(db, user.household_id, account_ids=account_id, until=today)
    result = allocation(
        ledger,
        (account_today(ledger, a, today) for a in ledger.accounts),
        include_property=include_property,
    )

    def out(group: str) -> list[AllocationSliceOut]:
        return [
            AllocationSliceOut(key=s.key, value_base=s.value, share=s.share)
            for s in result.groups[group]
        ]

    return PortfolioAllocationOut(
        as_of=today,
        base_currency=ledger.base,
        total_base=result.total,
        estimated=result.estimated,
        guessed_base=result.guessed,
        property_excluded_base=result.property_excluded,
        asset_class=out("asset_class"),
        wrapper=out("wrapper"),
        owner=out("owner"),
        provider=out("provider"),
        currency=out("currency"),
    )


@router.get("/portfolio/holdings")
async def portfolio_holdings(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> MergedHoldingsOut:
    """Today's holdings of the selected accounts (all by default) merged by instrument, cash by
    currency, and manual accounts' latest valuations (ADR 0011)."""
    today = date.today()
    ledger = await load_ledger(db, user.household_id, account_ids=account_id, until=today)
    merged = merged_holdings([account_today(ledger, a, today) for a in ledger.accounts])
    holdings = []
    for h in merged.holdings:
        instrument = ledger.instruments[h.instrument_id]
        holdings.append(
            MergedHoldingOut(
                instrument_id=h.instrument_id,
                name=instrument.name,
                isin=instrument.isin,
                currency=instrument.currency,
                quantity=h.quantity,
                price=h.price if h.priced else None,
                price_date=h.price_date if h.priced else None,
                value_base=h.value_base,
                book_cost_base=h.book_cost_base if h.cost_known else None,
                gain_base=(h.value_base - h.book_cost_base if h.priced and h.cost_known else None),
                estimated=h.estimated,
                allocation_guessed=instrument.allocation_guessed,
                accounts=[
                    HoldingAccountOut(account_id=a, quantity=q, value_base=v)
                    for a, q, v in h.accounts
                ],
            )
        )
    return MergedHoldingsOut(
        as_of=today,
        base_currency=ledger.base,
        total_base=merged.total,
        estimated=merged.estimated,
        holdings=holdings,
        cash=[
            MergedCashOut(
                currency=c.currency,
                amount=c.amount,
                amount_base=c.amount_base,
                account_ids=c.account_ids,
            )
            for c in merged.cash
        ],
        manual=[
            ManualHoldingOut(
                account_id=m.account_id,
                value_base=m.value_base,
                valuation_date=m.valuation_date,
                asset_class=m.asset_class,
            )
            for m in merged.manual
            if m.valuation_date is not None
        ],
    )


@router.get("/portfolio/income")
async def portfolio_income(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> PortfolioIncomeOut:
    """Dividends and interest of the selected accounts (all by default) by month: the last 12
    full months and the current month, in the base currency at each payment's date."""
    today = date.today()
    ledger = await load_ledger(db, user.household_id, account_ids=account_id, until=today)
    income = monthly_income(
        (t for rows in ledger.transactions.values() for t in rows), ledger.valuer, today
    )
    return PortfolioIncomeOut(
        as_of=today,
        base_currency=ledger.base,
        months=[
            IncomeMonthOut(month=m.month, dividends=m.dividends, interest=m.interest, total=m.total)
            for m in income.months
        ],
        trailing_12m_dividends=income.trailing_dividends,
        trailing_12m_interest=income.trailing_interest,
        trailing_12m_total=income.trailing_total,
        unconverted=income.unconverted,
    )


@router.get("/portfolio/returns")
async def portfolio_returns(
    user: CurrentUserDep,
    db: DbSession,
    account_id: Annotated[list[uuid.UUID] | None, Query()] = None,
) -> PortfolioReturnsOut:
    """Time- and money-weighted returns of the selected accounts (all by default) over YTD, 1,
    3 and 5 years and since inception, from the materialised daily valuations (ADR 0010)."""
    repo = DailyValuationsRepository(db, user.household_id)
    totals = totals_by_day(await repo.daily_totals(account_ids=account_id))
    return PortfolioReturnsOut(
        base_currency=await _valuations_currency(db, repo, user.household_id),
        periods=[PeriodReturnOut.model_validate(p) for p in returns_for(totals)],
    )
