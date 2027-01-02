"""Dividend and interest income by month (fireplan.portfolio.income, /portfolio/income)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fireplan.models import TransactionType as T
from fireplan.portfolio.fx import FxTable
from fireplan.portfolio.holdings import PriceBook, TxRow, Valuer
from fireplan.portfolio.income import add_months, monthly_income
from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument

D = Decimal
VALUER = Valuer(
    base="GBP",
    fx=FxTable(
        {
            "GBP": [(date(2025, 1, 2), D("0.8")), (date(2025, 6, 2), D("0.85"))],
            "USD": [(date(2025, 1, 2), D("1.0"))],
        }
    ),
    prices=PriceBook({}),
    instrument_currency={},
)


def tx(t: T, day: date, amount: str, currency: str = "GBP") -> TxRow:
    return TxRow(t, day, None, None, D(amount), currency)


def test_add_months() -> None:
    assert add_months(date(2025, 1, 1), -1) == date(2024, 12, 1)
    assert add_months(date(2025, 12, 1), 1) == date(2026, 1, 1)
    assert add_months(date(2025, 3, 1), -12) == date(2024, 3, 1)


def test_months_buckets_and_trailing_totals() -> None:
    today = date(2026, 3, 15)
    income = monthly_income(
        [
            tx(T.DIVIDEND, date(2025, 2, 28), "99"),  # before the window
            tx(T.DIVIDEND, date(2025, 3, 1), "10"),  # first full month
            tx(T.DIVIDEND, date(2025, 3, 20), "5"),
            tx(T.DIVIDEND, date(2025, 7, 1), "-2"),  # a reversal
            tx(T.INTEREST, date(2025, 12, 31), "3"),
            tx(T.INTEREST, date(2026, 3, 10), "7"),  # current month
            tx(T.INTEREST, date(2026, 3, 20), "50"),  # after today
            tx(T.FEE, date(2025, 5, 1), "-4"),  # not income
            tx(T.DIVIDEND, date(2025, 8, 1), "100", "USD"),  # 100 USD = 85 GBP on that day
            tx(T.DIVIDEND, date(2025, 9, 1), "10", "JPY"),  # no rate: left out
        ],
        VALUER,
        today,
    )
    assert income.months[0].month == date(2025, 3, 1)
    assert income.months[-1].month == date(2026, 3, 1)
    assert len(income.months) == 13
    by_month = {m.month: (m.dividends, m.interest) for m in income.months}
    assert by_month[date(2025, 3, 1)] == (D(15), D(0))
    assert by_month[date(2025, 7, 1)] == (D(-2), D(0))
    assert by_month[date(2025, 8, 1)] == (D(85), D(0))
    assert by_month[date(2025, 12, 1)] == (D(0), D(3))
    assert by_month[date(2026, 3, 1)] == (D(0), D(7))
    assert by_month[date(2025, 4, 1)] == (D(0), D(0))
    # 12 full months only: the current month's 7 isn't in the trailing totals.
    assert income.trailing_dividends == D(98)
    assert income.trailing_interest == D(3)
    assert income.trailing_total == D(101)
    assert income.unconverted == 1


def test_window_edges_gbx_and_leap_day() -> None:
    # Today is a leap day: the window is 2023-02-01 .. 2024-02-29.
    leap = date(2024, 2, 29)
    income = monthly_income(
        [
            tx(T.DIVIDEND, date(2023, 1, 31), "1"),  # the day before the window
            tx(T.DIVIDEND, date(2023, 2, 1), "2"),  # its first day
            tx(T.INTEREST, leap, "4"),  # today itself
            tx(T.DIVIDEND, date(2024, 1, 31), "1000", "GBX"),  # 1000p = £10
        ],
        VALUER,
        leap,
    )
    assert income.months[0].month == date(2023, 2, 1)
    assert income.months[0].dividends == D(2)
    assert income.months[-1].interest == D(4)
    assert income.months[-2].dividends == D(10)
    assert income.trailing_dividends == D(12) and income.trailing_interest == D(0)

    # Today on the 1st: the current month is just that day, and the window starts a year back.
    first = date(2025, 3, 1)
    income = monthly_income(
        [tx(T.INTEREST, first, "5"), tx(T.INTEREST, date(2024, 3, 1), "6")], VALUER, first
    )
    assert income.months[0].month == date(2024, 3, 1) and income.months[0].interest == D(6)
    assert income.months[-1].interest == D(5)
    assert income.trailing_interest == D(6)


def test_empty() -> None:
    income = monthly_income([], VALUER, date(2026, 1, 1))
    assert len(income.months) == 13 and income.trailing_total == 0


async def test_income_endpoint(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    isa = await make_account(client, name="ISA")
    gia = await make_account(client, name="GIA", wrapper="gia")
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")
    today = date.today()
    this_month = today.replace(day=1)
    last_month = add_months(this_month, -1)
    await add_tx(client, isa["id"], type="deposit", amount="100", trade_date=str(last_month))
    await add_tx(
        client,
        isa["id"],
        type="dividend",
        instrument_id=vwrl["id"],
        amount="12.5",
        trade_date=str(last_month),
    )
    await add_tx(client, gia["id"], type="interest", amount="3", trade_date=str(today))
    await add_tx(
        client, gia["id"], type="interest", amount="4", currency="USD", trade_date=str(today)
    )  # no USD rate in the test database

    result = (await client.get("/api/portfolio/income")).json()
    assert result["base_currency"] == "GBP"
    assert len(result["months"]) == 13
    assert result["months"][-1] == {
        "month": str(this_month),
        "dividends": "0",
        "interest": "3",
        "total": "3",
    }
    assert result["months"][-2]["dividends"] == "12.5"
    assert result["trailing_12m_dividends"] == "12.5"
    assert result["trailing_12m_interest"] == "0"
    assert result["trailing_12m_total"] == "12.5"
    assert result["unconverted"] == 1

    only_isa = (await client.get("/api/portfolio/income", params={"account_id": isa["id"]})).json()
    assert only_isa["months"][-1]["total"] == "0"
    assert only_isa["unconverted"] == 0

    # An unknown account id selects nothing (no error, no income).
    unknown = (
        await client.get(
            "/api/portfolio/income", params={"account_id": "00000000-0000-4000-8000-000000000000"}
        )
    ).json()
    assert unknown["trailing_12m_total"] == "0" and unknown["unconverted"] == 0
