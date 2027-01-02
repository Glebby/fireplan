"""Derived state from the ledger: positions, cash, book cost, values (ADR 0002, 0006).

Everything here is pure (no I/O) and works on already-loaded rows, so the same code serves
live holdings (API) and the materialised daily valuations (background job).
"""

from __future__ import annotations

import bisect
import sys
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from fireplan.models import TransactionType
from fireplan.portfolio.fx import FxTable
from fireplan.portfolio.ledger import EXTERNAL_FLOW_TYPES, is_cash_event

ZERO = Decimal(0)


@dataclass(frozen=True)
class TxRow:
    """The fields of a transaction the derivations need (decoupled from the ORM)."""

    type: TransactionType
    trade_date: date
    instrument_id: uuid.UUID | None
    quantity: Decimal | None
    amount: Decimal
    currency: str
    price: Decimal | None = None
    book_cost: Decimal | None = None
    execution_order: int | None = None


@dataclass(frozen=True)
class PriceQuote:
    price: Decimal
    price_date: date
    estimated: bool  # from a trade price rather than a market close


class PriceBook:
    """Latest price on or before a date: market closes first, else the last trade price."""

    def __init__(
        self,
        market: dict[uuid.UUID, list[tuple[date, Decimal]]],
        trades: dict[uuid.UUID, list[tuple[date, Decimal]]] | None = None,
    ) -> None:
        self._market = {i: ([d for d, _ in s], [p for _, p in s]) for i, s in market.items()}
        self._trades = {
            i: ([d for d, _ in s], [p for _, p in s]) for i, s in (trades or {}).items()
        }

    @staticmethod
    def _find(
        series: dict[uuid.UUID, tuple[list[date], list[Decimal]]], iid: uuid.UUID, on: date
    ) -> tuple[date, Decimal] | None:
        if iid not in series:
            return None
        dates, values = series[iid]
        i = bisect.bisect_right(dates, on) - 1
        return (dates[i], values[i]) if i >= 0 else None

    def with_trades(self, transactions: Iterable[TxRow]) -> PriceBook:
        """The same market prices, with trade prices taken from `transactions` instead."""
        book = PriceBook({})
        book._market = self._market
        book._trades = {
            i: ([d for d, _ in s], [p for _, p in s])
            for i, s in self.trade_prices(transactions).items()
        }
        return book

    def market_close(self, instrument_id: uuid.UUID, on: date) -> Decimal | None:
        """Latest market close on or before `on` (no trade-price fallback)."""
        hit = self._find(self._market, instrument_id, on)
        return hit[1] if hit else None

    def quote(self, instrument_id: uuid.UUID, on: date) -> PriceQuote | None:
        hit = self._find(self._market, instrument_id, on)
        if hit:
            return PriceQuote(hit[1], hit[0], estimated=False)
        hit = self._find(self._trades, instrument_id, on)
        if hit:
            return PriceQuote(hit[1], hit[0], estimated=True)
        return None

    @staticmethod
    def trade_prices(transactions: Iterable[TxRow]) -> dict[uuid.UUID, list[tuple[date, Decimal]]]:
        out: dict[uuid.UUID, dict[date, Decimal]] = {}
        for tx in transactions:
            if tx.instrument_id and tx.price is not None and tx.price > 0:
                out.setdefault(tx.instrument_id, {})[tx.trade_date] = tx.price
        return {i: sorted(s.items()) for i, s in out.items()}


@dataclass
class Position:
    quantity: Decimal = ZERO
    cost_base: Decimal = ZERO
    # False after a buy whose cost couldn't be converted to the base currency (no rate).
    cost_known: bool = True


@dataclass
class LedgerState:
    positions: dict[uuid.UUID, Position] = field(default_factory=dict)
    cash: dict[str, Decimal] = field(default_factory=dict)
    net_contributions: Decimal = ZERO  # base currency
    missing: set[str] = field(default_factory=set)
    # First day the account's cash is tracked; None = not tracked (ADR 0008).
    cash_from: date | None = None

    def tracks_cash(self, on: date) -> bool:
        return self.cash_from is not None and on >= self.cash_from


def cash_tracked_from(transactions: Iterable[TxRow]) -> date | None:
    """Date of the account's first cash event (deposit, withdrawal, cash transfer, opening cash,
    cash adjustment). Earlier transactions don't move a cash balance."""
    dates = [t.trade_date for t in transactions if is_cash_event(t.type, t.instrument_id)]
    return min(dates) if dates else None


@dataclass(frozen=True)
class Valuer:
    """Everything needed to put a base-currency value on positions and cash."""

    base: str
    fx: FxTable
    prices: PriceBook
    instrument_currency: dict[uuid.UUID, str]

    def to_base(self, amount: Decimal, currency: str, on: date) -> Decimal | None:
        return self.fx.convert(amount, currency, self.base, on)

    def units_value(
        self, instrument_id: uuid.UUID, quantity: Decimal, on: date
    ) -> tuple[Decimal | None, bool]:
        """(value in base currency, estimated?)"""
        quote = self.prices.quote(instrument_id, on)
        if quote is None:
            return None, True
        value = self.to_base(quantity * quote.price, self.instrument_currency[instrument_id], on)
        return value, quote.estimated


def apply(state: LedgerState, tx: TxRow, valuer: Valuer) -> None:
    """Fold one transaction into the state. Book cost uses a pooled average cost."""
    if tx.amount:
        if state.tracks_cash(tx.trade_date):
            state.cash[tx.currency] = state.cash.get(tx.currency, ZERO) + tx.amount
        else:
            # Untracked cash: the money came from (or went to) outside the account.
            outside = valuer.to_base(-tx.amount, tx.currency, tx.trade_date)
            if outside is None:
                state.missing.add(f"flow:{tx.trade_date.isoformat()}")
            else:
                state.net_contributions += outside

    qty = tx.quantity or ZERO
    if tx.instrument_id is not None and qty:
        pos = state.positions.setdefault(tx.instrument_id, Position())
        if qty > 0:
            cost = _incoming_cost(tx, valuer)
            if cost is None:
                state.missing.add(f"fx:{tx.currency}")
                pos.cost_known = False  # counted as 0, so the book cost is incomplete
                cost = ZERO
            # A split adds units at no cost; buys/transfers in add their cost.
            pos.cost_base += cost if tx.type is not TransactionType.SPLIT else ZERO
        elif pos.quantity > 0:
            fraction = min(-qty / pos.quantity, Decimal(1))
            if tx.type is not TransactionType.SPLIT:
                pos.cost_base -= pos.cost_base * fraction
        pos.quantity += qty
        if pos.quantity <= 0:
            pos.cost_base = ZERO
            pos.cost_known = True  # sold out: a new holding starts from a clean cost

    if tx.type in EXTERNAL_FLOW_TYPES:
        flow = _flow_value(tx, valuer)
        if flow is None:
            state.missing.add(f"flow:{tx.trade_date.isoformat()}")
        else:
            state.net_contributions += flow


def _incoming_cost(tx: TxRow, valuer: Valuer) -> Decimal | None:
    if tx.type is TransactionType.BUY:
        return valuer.to_base(-tx.amount, tx.currency, tx.trade_date)
    if tx.book_cost is not None:
        return valuer.to_base(tx.book_cost, tx.currency, tx.trade_date)
    if tx.price is not None and tx.quantity and tx.instrument_id:
        currency = valuer.instrument_currency.get(tx.instrument_id, tx.currency)
        return valuer.to_base(tx.price * tx.quantity, currency, tx.trade_date)
    return ZERO


def _flow_value(tx: TxRow, valuer: Valuer) -> Decimal | None:
    """Base-currency value of money or units entering (+) or leaving (-) the account."""
    if tx.instrument_id is None or not tx.quantity:
        return valuer.to_base(tx.amount, tx.currency, tx.trade_date)
    value, _ = valuer.units_value(tx.instrument_id, tx.quantity, tx.trade_date)
    if value is not None:
        return value
    if tx.book_cost is not None:
        cost = valuer.to_base(tx.book_cost, tx.currency, tx.trade_date)
        return None if cost is None else (cost if tx.quantity > 0 else -cost)
    return None


def units_on(transactions: Iterable[TxRow], instrument_id: uuid.UUID, on: date) -> Decimal:
    return sum(
        (
            t.quantity
            for t in transactions
            if t.instrument_id == instrument_id and t.quantity and t.trade_date <= on
        ),
        ZERO,
    )


def cash_on(
    transactions: Sequence[TxRow], valuer: Valuer, currency: str, on: date
) -> tuple[Decimal, bool]:
    """(cash balance in `currency` at the end of `on`, was cash already tracked by then?). The
    balance is computed as if tracking started on `on` at the latest, so trades that day count:
    it's the figure a broker statement for that day is compared with."""
    probe = TxRow(TransactionType.CASH_ADJUSTMENT, on, None, None, ZERO, currency)
    state = replay([*transactions, probe], valuer, until=on)
    tracked = any(
        is_cash_event(t.type, t.instrument_id) and t.trade_date <= on for t in transactions
    )
    return state.cash.get(currency, ZERO), tracked


def replay_order(t: TxRow) -> tuple[date, bool, int]:
    """Transactions are applied by date. A split comes first on its day: it's effective from
    the start of the day, so a same-day sale is of the split units (otherwise selling more units
    than were held would clear the book cost). Within a day, execution_order (from the broker's
    timestamp) sorts next; transactions without one keep their given order (stable sort)."""
    return (
        t.trade_date,
        t.type is not TransactionType.SPLIT,
        t.execution_order if t.execution_order is not None else sys.maxsize,
    )


def replay(transactions: Iterable[TxRow], valuer: Valuer, until: date | None = None) -> LedgerState:
    txs = sorted(transactions, key=replay_order)
    state = LedgerState(cash_from=cash_tracked_from(txs))
    for tx in txs:
        if until and tx.trade_date > until:
            break
        apply(state, tx, valuer)
    return state


@dataclass(frozen=True)
class StateValue:
    total: Decimal
    estimated: bool
    missing: frozenset[str]


def value_state(state: LedgerState, valuer: Valuer, on: date) -> StateValue:
    total = ZERO
    estimated = False
    missing: set[str] = set()
    for iid, pos in state.positions.items():
        if not pos.quantity:
            continue
        value, est = valuer.units_value(iid, pos.quantity, on)
        if value is None:
            # No price at all: fall back to book cost so totals aren't wildly off.
            missing.add(f"price:{iid}")
            value, est = pos.cost_base, True
        total += value
        estimated = estimated or est
    for currency, amount in state.cash.items():
        if not amount:
            continue
        value_base = valuer.to_base(amount, currency, on)
        if value_base is None:
            missing.add(f"fx:{currency}")
            estimated = True
            continue
        total += value_base
    return StateValue(total, estimated, frozenset(missing))


# --- daily series -------------------------------------------------------------------------


@dataclass(frozen=True)
class DayValue:
    day: date
    value: Decimal
    net_contributions: Decimal
    estimated: bool


def _days(start: date, end: date) -> Iterable[date]:
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def ledger_series(transactions: Sequence[TxRow], valuer: Valuer, end: date) -> list[DayValue]:
    """Value at the end of every calendar day from the first transaction to `end`."""
    txs = sorted(transactions, key=replay_order)
    if not txs or txs[0].trade_date > end:
        return []
    state = LedgerState(cash_from=cash_tracked_from(txs))
    out: list[DayValue] = []
    i = 0
    for day in _days(txs[0].trade_date, end):
        while i < len(txs) and txs[i].trade_date <= day:
            apply(state, txs[i], valuer)
            i += 1
        v = value_state(state, valuer, day)
        out.append(DayValue(day, v.total, state.net_contributions, v.estimated))
    return out


def manual_series(
    valuations: Sequence[tuple[date, Decimal]], currency: str, valuer: Valuer, end: date
) -> list[DayValue]:
    """Step-wise between dated valuations. Contributions are unknown for manual accounts, so the
    first valuation counts as the opening contribution and later changes as growth.

    Until the currency has an exchange rate (rates carry forward, so that's only before its first
    one), the value is unknown: 0 and estimated, with no contribution. The first value that
    converts is the opening contribution, so the rate arriving doesn't look like growth."""
    vals = sorted(valuations)
    if not vals or vals[0][0] > end:
        return []
    out: list[DayValue] = []
    opening: Decimal | None = None
    i = 0
    current = vals[0][1]
    for day in _days(vals[0][0], end):
        while i < len(vals) and vals[i][0] <= day:
            current = vals[i][1]
            i += 1
        value = valuer.to_base(current, currency, day)
        if opening is None and value is not None:
            opening = value
        out.append(
            DayValue(day, value if value is not None else ZERO, opening or ZERO, value is None)
        )
    return out


def manual_value_on(
    valuations: Sequence[tuple[date, Decimal]], on: date
) -> tuple[date, Decimal] | None:
    latest = None
    for d, v in sorted(valuations):
        if d > on:
            break
        latest = (d, v)
    return latest


__all__ = [
    "DayValue",
    "LedgerState",
    "Position",
    "PriceBook",
    "PriceQuote",
    "StateValue",
    "TxRow",
    "Valuer",
    "apply",
    "cash_tracked_from",
    "ledger_series",
    "manual_series",
    "manual_value_on",
    "replay",
    "value_state",
]
