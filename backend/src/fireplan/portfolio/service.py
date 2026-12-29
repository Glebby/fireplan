"""Loads ledger data for a household and derives holdings, summaries and daily valuations."""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from fireplan.models import Account, AccountKind, Household, Instrument, Transaction
from fireplan.portfolio.fx import load_fx
from fireplan.portfolio.holdings import (
    DayValue,
    PriceBook,
    TxRow,
    Valuer,
    ledger_series,
    manual_series,
    manual_value_on,
    replay,
    value_state,
)
from fireplan.repositories.portfolio import (
    AccountsRepository,
    DailyValuationsRepository,
    InstrumentsRepository,
    PricesRepository,
    TransactionsRepository,
    ValuationsRepository,
)
from sqlalchemy.ext.asyncio import AsyncSession

ZERO = Decimal(0)


def tx_row(tx: Transaction) -> TxRow:
    return TxRow(
        type=tx.type,
        trade_date=tx.trade_date,
        instrument_id=tx.instrument_id,
        quantity=tx.quantity,
        amount=tx.amount,
        currency=tx.currency,
        price=tx.price,
        book_cost=tx.book_cost,
        execution_order=tx.execution_order,
    )


@dataclass
class HouseholdLedger:
    """Everything needed to value a household's accounts, loaded in a handful of queries."""

    base: str
    accounts: Sequence[Account]
    instruments: dict[uuid.UUID, Instrument]
    transactions: dict[uuid.UUID, list[TxRow]]  # by account
    valuations: dict[uuid.UUID, list[tuple[date, Decimal]]]  # by manual account
    valuer: Valuer


async def load_ledger(
    db: AsyncSession,
    household_id: uuid.UUID,
    *,
    account_ids: Iterable[uuid.UUID] | None = None,
    until: date | None = None,
    extra_instruments: Iterable[uuid.UUID] = (),
    extra_currencies: Iterable[str] = (),
) -> HouseholdLedger:
    """`extra_*` (e.g. from a staged import) load more market prices and FX rates, so rows that
    aren't in the ledger yet can be valued alongside it (use `valuer.prices.with_trades` to add
    their trade prices)."""
    household = await db.get_one(Household, household_id)
    accounts = list(await AccountsRepository(db, household_id).list())
    if account_ids is not None:
        wanted = set(account_ids)
        accounts = [a for a in accounts if a.id in wanted]
    ids = [a.id for a in accounts]

    txs: dict[uuid.UUID, list[TxRow]] = {a.id: [] for a in accounts}
    for tx in await TransactionsRepository(db, household_id).all_for_accounts(ids):
        if until is None or tx.trade_date <= until:
            txs[tx.account_id].append(tx_row(tx))
    vals: dict[uuid.UUID, list[tuple[date, Decimal]]] = {a.id: [] for a in accounts}
    for v in await ValuationsRepository(db, household_id).all_for_accounts(ids):
        vals[v.account_id].append((v.valuation_date, v.value))

    instruments = {i.id: i for i in await InstrumentsRepository(db, household_id).list()}
    ledger_rows = [t for rows in txs.values() for t in rows]
    used = {t.instrument_id for t in ledger_rows if t.instrument_id}
    used |= {i for i in extra_instruments if i in instruments}
    market: dict[uuid.UUID, list[tuple[date, Decimal]]] = {}
    for p in await PricesRepository(db, household_id).all_for_instruments(used, until=until):
        market.setdefault(p.instrument_id, []).append((p.price_date, p.close))

    currencies = {household.base_currency}
    currencies |= {a.currency for a in accounts}
    currencies |= {t.currency for t in ledger_rows}
    currencies |= set(extra_currencies)
    currencies |= {instruments[i].currency for i in used}
    fx = await load_fx(db, currencies, until)

    valuer = Valuer(
        base=household.base_currency,
        fx=fx,
        prices=PriceBook(market, PriceBook.trade_prices(ledger_rows)),
        instrument_currency={i: inst.currency for i, inst in instruments.items()},
    )
    return HouseholdLedger(household.base_currency, accounts, instruments, txs, vals, valuer)


# --- live values --------------------------------------------------------------------------


@dataclass(frozen=True)
class AccountValue:
    account_id: uuid.UUID
    value: Decimal | None  # base currency; None for an account with no data yet
    estimated: bool
    missing: frozenset[str]


def account_value(ledger: HouseholdLedger, account: Account, on: date) -> AccountValue:
    if account.kind is AccountKind.MANUAL:
        latest = manual_value_on(ledger.valuations[account.id], on)
        if latest is None:
            return AccountValue(account.id, None, False, frozenset())
        value = ledger.valuer.to_base(latest[1], account.currency, on)
        if value is None:
            return AccountValue(account.id, None, True, frozenset({f"fx:{account.currency}"}))
        return AccountValue(account.id, value, False, frozenset())

    rows = ledger.transactions[account.id]
    if not rows:
        return AccountValue(account.id, None, False, frozenset())
    state = replay(rows, ledger.valuer, until=on)
    v = value_state(state, ledger.valuer, on)
    return AccountValue(account.id, v.total, v.estimated, v.missing | state.missing)


# --- materialised daily valuations --------------------------------------------------------


def account_series(ledger: HouseholdLedger, account: Account, end: date) -> list[DayValue]:
    if account.kind is AccountKind.MANUAL:
        return manual_series(ledger.valuations[account.id], account.currency, ledger.valuer, end)
    return ledger_series(ledger.transactions[account.id], ledger.valuer, end)


async def recompute_daily_valuations(
    db: AsyncSession, household_id: uuid.UUID, today: date
) -> dict[str, int]:
    """Rebuilds the household's daily_valuations rows. Returns counts for the job log."""
    ledger = await load_ledger(db, household_id, until=today)
    rows: list[dict[str, Any]] = []
    estimated_accounts = 0
    places = Decimal("0.000001")
    for account in ledger.accounts:
        series = account_series(ledger, account, today)
        if any(d.estimated for d in series):
            estimated_accounts += 1
        rows.extend(
            {
                "account_id": account.id,
                "valuation_date": d.day,
                "currency": ledger.base,
                "value": d.value.quantize(places),
                "net_contributions": d.net_contributions.quantize(places),
                "estimated": d.estimated,
            }
            for d in series
        )
    await DailyValuationsRepository(db, household_id).replace(rows)
    return {
        "accounts": len(ledger.accounts),
        "rows": len(rows),
        "estimated_accounts": estimated_accounts,
    }
