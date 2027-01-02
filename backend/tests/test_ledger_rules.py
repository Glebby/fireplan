"""Pure tests: ledger sign rules, FX conversion, price lookup, replay and daily series."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from fireplan.models import TransactionType as T
from fireplan.portfolio import ledger
from fireplan.portfolio.fx import FxTable
from fireplan.portfolio.holdings import (
    PriceBook,
    TxRow,
    Valuer,
    ledger_series,
    manual_series,
    replay,
    value_state,
)
from fireplan.schemas.types import format_decimal

D = Decimal
VWRL = uuid.uuid4()
ISF = uuid.uuid4()


def entry(t: T, inst: uuid.UUID | None, qty: str | None, amount: str) -> ledger.LedgerEntry:
    return ledger.LedgerEntry(t, inst, D(qty) if qty else None, D(amount))


@pytest.mark.parametrize(
    ("e", "ok"),
    [
        (entry(T.BUY, VWRL, "10", "-1000"), True),
        (entry(T.BUY, VWRL, "-10", "-1000"), False),
        (entry(T.BUY, VWRL, "10", "1000"), False),
        (entry(T.BUY, None, "10", "-1000"), False),
        (entry(T.SELL, VWRL, "-5", "600"), True),
        (entry(T.SELL, VWRL, "5", "600"), False),
        (entry(T.DIVIDEND, VWRL, None, "12.5"), True),
        (entry(T.DIVIDEND, VWRL, None, "-12.5"), False),
        (entry(T.DEPOSIT, None, None, "500"), True),
        (entry(T.DEPOSIT, VWRL, None, "500"), False),
        (entry(T.WITHDRAWAL, None, None, "500"), False),
        (entry(T.FEE, None, None, "-3"), True),
        (entry(T.INTEREST, None, None, "-1"), True),
        (entry(T.OPENING_POSITION, VWRL, "100", "0"), True),
        (entry(T.OPENING_POSITION, None, None, "250"), True),
        (entry(T.OPENING_POSITION, VWRL, "100", "-50"), False),
        (entry(T.TRANSFER_OUT, VWRL, "-3", "0"), True),
        (entry(T.TRANSFER_OUT, None, None, "-30"), True),
        (entry(T.TRANSFER_IN, None, None, "-30"), False),
        (entry(T.SPLIT, VWRL, "90", "0"), True),
        (entry(T.SPLIT, VWRL, "90", "1"), False),
        (entry(T.CONVERSION_OUT, VWRL, "-100", "0"), True),
        (entry(T.CONVERSION_OUT, VWRL, "100", "0"), False),
        (entry(T.CONVERSION_OUT, VWRL, "-100", "5"), False),
        (entry(T.CONVERSION_IN, VWRL, "100", "0"), True),
        (entry(T.CONVERSION_IN, VWRL, "-100", "0"), False),
        (entry(T.FX, None, None, "-100"), True),
    ],
)
def test_sign_rules(e: ledger.LedgerEntry, ok: bool) -> None:
    assert (ledger.validate(e) is None) is ok, ledger.validate(e)


def test_book_cost_only_for_incoming_units() -> None:
    e = ledger.LedgerEntry(T.OPENING_POSITION, VWRL, D(10), D(0), book_cost=D(900))
    assert ledger.validate(e) is None
    e = ledger.LedgerEntry(T.CONVERSION_IN, VWRL, D(10), D(0), book_cost=D(500))
    assert ledger.validate(e) is None
    e = ledger.LedgerEntry(T.BUY, VWRL, D(10), D(-900), book_cost=D(900))
    assert ledger.validate(e) is not None
    e = ledger.LedgerEntry(T.CONVERSION_OUT, VWRL, D(-10), D(0), book_cost=D(500))
    assert ledger.validate(e) is not None


def test_normalise_signs_for_unsigned_broker_rows() -> None:
    assert ledger.normalise_signs(T.BUY, D(10), D(1000)) == (D(10), D(-1000))
    assert ledger.normalise_signs(T.SELL, D(10), D(1000)) == (D(-10), D(1000))
    assert ledger.normalise_signs(T.WITHDRAWAL, None, D(50)) == (None, D(-50))
    assert ledger.normalise_signs(T.FX, None, D(-50)) == (None, D(-50))


def test_dedupe_hash_ignores_decimal_formatting() -> None:
    account = uuid.uuid4()

    def h(quantity: str, amount: str) -> str:
        return ledger.dedupe_hash(
            account_id=account,
            trade_date=date(2025, 1, 2),
            tx_type=T.BUY,
            instrument_id=VWRL,
            quantity=D(quantity),
            amount=D(amount),
            currency="GBP",
        )

    assert h("10.000000", "-1000.50") == h("10", "-1000.500000") != h("10", "-1000.49")


def test_format_decimal() -> None:
    assert format_decimal(D("1.500000")) == "1.5"
    assert format_decimal(D("100")) == "100"
    assert format_decimal(D("1E+2")) == "100"
    assert format_decimal(D("-0.000000")) == "0"


# --- FX ---------------------------------------------------------------------------------

FX = FxTable(
    {
        "GBP": [(date(2025, 1, 2), D("0.8")), (date(2025, 1, 6), D("0.85"))],
        "USD": [(date(2025, 1, 2), D("1.04"))],
    }
)


def test_fx_cross_rates_and_carry_forward() -> None:
    assert FX.rate("EUR", "GBP", date(2025, 1, 2)) == D("0.8")
    # Weekend: last rate on or before.
    assert FX.rate("EUR", "GBP", date(2025, 1, 4)) == D("0.8")
    assert FX.rate("EUR", "GBP", date(2025, 1, 6)) == D("0.85")
    assert FX.rate("USD", "GBP", date(2025, 1, 2)) == D("0.8") / D("1.04")
    assert FX.rate("GBP", "USD", date(2025, 1, 1)) is None  # before the first rate


def test_gbx_is_pence() -> None:
    assert FX.convert(D(12345), "GBX", "GBP", date(2025, 1, 2)) == D("123.45")
    assert FX.convert(D(1), "GBP", "GBX", date(2025, 1, 2)) == D(100)
    assert FX.convert(D(100), "GBX", "EUR", date(2025, 1, 2)) == D(1) / D("0.8")


# --- holdings ---------------------------------------------------------------------------


def valuer(market: dict[uuid.UUID, list[tuple[date, Decimal]]] | None = None) -> Valuer:
    return Valuer(
        base="GBP",
        fx=FX,
        prices=PriceBook(market or {}),
        instrument_currency={VWRL: "GBP", ISF: "GBX"},
    )


def tx(t: T, day: int, inst: uuid.UUID | None, qty: str | None, amount: str, **kw: object) -> TxRow:
    return TxRow(
        type=t,
        trade_date=date(2025, 1, day),
        instrument_id=inst,
        quantity=D(qty) if qty else None,
        amount=D(amount),
        currency=str(kw.get("currency", "GBP")),
        price=D(str(kw["price"])) if "price" in kw else None,
        book_cost=D(str(kw["book_cost"])) if "book_cost" in kw else None,
    )


def test_replay_average_cost_and_cash() -> None:
    rows = [
        tx(T.DEPOSIT, 2, None, None, "10000"),
        tx(T.BUY, 2, VWRL, "100", "-1000"),
        tx(T.BUY, 3, VWRL, "100", "-3000"),
        tx(T.SELL, 6, VWRL, "-50", "1500"),
        tx(T.DIVIDEND, 6, VWRL, None, "25"),
    ]
    state = replay(rows, valuer())
    pos = state.positions[VWRL]
    assert pos.quantity == 150
    assert pos.cost_base == D(3000)  # 4000 * 150/200
    assert state.cash == {"GBP": D(7525)}
    assert state.net_contributions == D(10000)


def test_split_keeps_cost_and_gbx_values_in_pounds() -> None:
    rows = [
        tx(T.OPENING_POSITION, 2, ISF, "10", "0", book_cost="70"),
        tx(T.SPLIT, 3, ISF, "90", "0"),
    ]
    v = valuer({ISF: [(date(2025, 1, 2), D(800)), (date(2025, 1, 3), D(80))]})
    state = replay(rows, v)
    assert state.positions[ISF].quantity == 100
    assert state.positions[ISF].cost_base == D(70)
    # 100 units at 80p = £80.
    assert value_state(state, v, date(2025, 1, 3)).total == D(80)
    # The opening position contributed its market value on the day: 10 x 800p.
    assert state.net_contributions == D(80)


def test_conversion_transfers_cost_and_is_not_a_contribution() -> None:
    NEW = uuid.uuid4()
    v = valuer({VWRL: [(date(2025, 1, 2), D(10))], NEW: [(date(2025, 1, 5), D(15))]})
    v = Valuer(v.base, v.fx, v.prices, {**v.instrument_currency, NEW: "GBP"})
    rows = [
        tx(T.DEPOSIT, 2, None, None, "1000"),
        tx(T.BUY, 2, VWRL, "100", "-1000"),
        TxRow(T.CONVERSION_OUT, date(2025, 1, 5), VWRL, D(-100), D(0), "GBP"),
        TxRow(T.CONVERSION_IN, date(2025, 1, 5), NEW, D(200), D(0), "GBP", book_cost=D(1000)),
    ]
    state = replay(rows, v)
    assert VWRL not in state.positions or state.positions[VWRL].quantity == 0
    assert state.positions[NEW].quantity == D(200)
    assert state.positions[NEW].cost_base == D(1000)
    assert state.net_contributions == D(1000)


def test_missing_price_falls_back_to_trade_price_then_book_cost() -> None:
    v = Valuer("GBP", FX, PriceBook({}, {VWRL: [(date(2025, 1, 2), D(11))]}), {VWRL: "GBP"})
    rows = [tx(T.DEPOSIT, 1, None, None, "100"), tx(T.BUY, 2, VWRL, "10", "-100", price="10")]
    state = replay(rows, v)
    value = value_state(state, v, date(2025, 1, 5))
    assert value.total == D(110)  # 10 x 11 (trade price) + 0 cash
    assert value.estimated

    v_none = valuer()
    state = replay([tx(T.OPENING_POSITION, 2, VWRL, "10", "0", book_cost="95")], v_none)
    value = value_state(state, v_none, date(2025, 1, 5))
    assert value.total == D(95) and value.estimated
    assert f"price:{VWRL}" in value.missing


def test_ledger_series_is_daily_with_contributions() -> None:
    v = valuer({VWRL: [(date(2025, 1, 2), D(10)), (date(2025, 1, 6), D(12))]})
    rows = [tx(T.DEPOSIT, 2, None, None, "1000"), tx(T.BUY, 2, VWRL, "100", "-1000")]
    series = ledger_series(rows, v, date(2025, 1, 6))
    assert [p.day.day for p in series] == [2, 3, 4, 5, 6]
    assert [p.value for p in series] == [D(1000)] * 4 + [D(1200)]
    assert all(p.net_contributions == D(1000) for p in series)


def test_cash_adjustment_rules() -> None:
    assert ledger.validate(entry(T.CASH_ADJUSTMENT, None, None, "0")) is None
    assert ledger.validate(entry(T.CASH_ADJUSTMENT, None, None, "-25")) is None
    assert ledger.validate(entry(T.CASH_ADJUSTMENT, VWRL, None, "5")) is not None
    assert ledger.validate(entry(T.CASH_ADJUSTMENT, VWRL, "1", "0")) is not None


def test_trades_only_account_does_not_track_cash() -> None:
    """ADR 0008: with no cash events, buys are money in, sales and income money out."""
    v = valuer({VWRL: [(date(2025, 1, 2), D(10)), (date(2025, 1, 6), D(12))]})
    rows = [
        tx(T.BUY, 2, VWRL, "100", "-1000"),
        tx(T.SELL, 6, VWRL, "-50", "600"),
        tx(T.DIVIDEND, 6, VWRL, None, "5"),
    ]
    state = replay(rows, v)
    assert state.cash_from is None and state.cash == {}
    assert state.net_contributions == D(1000) - D(600) - D(5)
    assert value_state(state, v, date(2025, 1, 6)).total == D(600)  # 50 x 12, no cash

    series = ledger_series(rows, v, date(2025, 1, 6))
    assert [p.value for p in series] == [D(1000)] * 4 + [D(600)]
    assert [p.net_contributions for p in series] == [D(1000)] * 4 + [D(395)]


def test_cash_is_tracked_from_the_first_cash_event() -> None:
    v = valuer({VWRL: [(date(2025, 1, 2), D(10))]})
    rows = [
        tx(T.BUY, 2, VWRL, "100", "-1000"),  # before tracking: a contribution
        tx(T.SELL, 4, VWRL, "-50", "500"),  # tracking starts on the 4th: proceeds stay as cash
        tx(T.CASH_ADJUSTMENT, 4, None, None, "20"),  # the broker showed £520
        tx(T.WITHDRAWAL, 5, None, None, "-300"),
    ]
    state = replay(rows, v)
    assert state.cash_from == date(2025, 1, 4)
    assert state.cash == {"GBP": D(220)}
    assert state.net_contributions == D(1000) + D(20) - D(300)
    assert value_state(state, v, date(2025, 1, 5)).total == D(500) + D(220)


def test_manual_series_is_stepwise_in_base_currency() -> None:
    series = manual_series(
        [(date(2025, 1, 2), D(100)), (date(2025, 1, 4), D(200))], "EUR", valuer(), date(2025, 1, 5)
    )
    assert [p.value for p in series] == [D(80), D(80), D(160), D(160)]
    assert all(p.net_contributions == D(80) for p in series)


def test_manual_series_opens_when_the_first_rate_arrives() -> None:
    """Before the currency's first exchange rate the value is unknown; the first converted value
    is the opening contribution, so the rate arriving isn't counted as growth."""
    series = manual_series([(date(2025, 1, 1), D(100))], "EUR", valuer(), date(2025, 1, 3))
    assert [(p.value, p.net_contributions, p.estimated) for p in series] == [
        (D(0), D(0), True),
        (D(80), D(80), False),
        (D(80), D(80), False),
    ]


def test_execution_order_sorts_same_day_trades() -> None:
    """A same-day sale imported after a later repurchase: execution_order fixes the replay."""
    rows = [
        tx(T.DEPOSIT, 2, None, None, "10000"),
        tx(T.BUY, 2, VWRL, "100", "-1000"),
        # Sale at 10:00, repurchase at 14:00 — but listed in the wrong order.
        # Without execution_order the sale comes first (original order), clearing 50% of cost.
        TxRow(
            T.BUY, date(2025, 1, 6), VWRL, D(50), D(-800), "GBP", price=D(16), execution_order=50400
        ),  # 14:00:00
        TxRow(
            T.SELL,
            date(2025, 1, 6),
            VWRL,
            D(-50),
            D(750),
            "GBP",
            price=D(15),
            execution_order=36000,
        ),  # 10:00:00
    ]
    state = replay(rows, valuer())
    # The sell at 10:00 should be replayed first: it disposes 50 of the 100 units bought at £10,
    # clearing half of the £1000 cost base → £500 remains for 50 units.
    # Then the buy at 14:00 adds 50 units at £800, raising the cost base to £1300 for 100 units.
    assert state.positions[VWRL].quantity == D(100)
    assert state.positions[VWRL].cost_base == D(1300)


def test_execution_order_none_preserves_given_order() -> None:
    """Transactions without execution_order keep their given (input) order via stable sort."""
    rows = [
        tx(T.DEPOSIT, 2, None, None, "10000"),
        tx(T.BUY, 2, VWRL, "100", "-1000"),
        tx(T.SELL, 6, VWRL, "-50", "750"),
        tx(T.BUY, 6, VWRL, "50", "-800"),
    ]
    state = replay(rows, valuer())
    # Sale first (given order): disposes 50 of 100 at £10 each → £500 cost for 50 remaining.
    # Buy adds 50 at £800 → cost = £500 + £800 = £1300.
    assert state.positions[VWRL].quantity == D(100)
    assert state.positions[VWRL].cost_base == D(1300)
