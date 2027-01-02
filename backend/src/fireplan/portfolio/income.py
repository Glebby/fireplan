"""Dividend and interest income by month (dashboard, #42).

- Income is the ``dividend`` and ``interest`` transactions of the selected accounts, converted to
  the base currency at the rate on their trade date (the latest rate on or before it). Reversals
  (negative amounts) reduce the month they fall in.
- The window is the last 12 full months plus the current month to date: 13 bars, oldest first,
  with empty months as 0. The trailing-12-month totals cover the 12 full months only, so a
  partial current month doesn't make them look seasonal.
- Transactions with no rate for their currency on or before their date are left out and counted
  (``unconverted``).
- "Today" is the server's date, as on the other portfolio endpoints.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fireplan.models import TransactionType
from fireplan.portfolio.holdings import TxRow, Valuer

ZERO = Decimal(0)
FULL_MONTHS = 12


def month_start(day: date) -> date:
    return day.replace(day=1)


def add_months(month: date, n: int) -> date:
    index = month.year * 12 + (month.month - 1) + n
    return date(index // 12, index % 12 + 1, 1)


@dataclass
class IncomeMonth:
    month: date  # first day of the month
    dividends: Decimal = ZERO
    interest: Decimal = ZERO

    @property
    def total(self) -> Decimal:
        return self.dividends + self.interest


@dataclass(frozen=True)
class Income:
    months: list[IncomeMonth]  # FULL_MONTHS full months, then the current month
    trailing_dividends: Decimal
    trailing_interest: Decimal
    unconverted: int

    @property
    def trailing_total(self) -> Decimal:
        return self.trailing_dividends + self.trailing_interest


def monthly_income(transactions: Iterable[TxRow], valuer: Valuer, today: date) -> Income:
    current = month_start(today)
    first = add_months(current, -FULL_MONTHS)
    months = [IncomeMonth(add_months(first, i)) for i in range(FULL_MONTHS + 1)]
    index = {m.month: m for m in months}
    unconverted = 0
    for tx in transactions:
        if tx.type not in (TransactionType.DIVIDEND, TransactionType.INTEREST):
            continue
        if not (first <= tx.trade_date <= today):
            continue
        amount = valuer.to_base(tx.amount, tx.currency, tx.trade_date)
        if amount is None:
            unconverted += 1
            continue
        bucket = index[month_start(tx.trade_date)]
        if tx.type is TransactionType.DIVIDEND:
            bucket.dividends += amount
        else:
            bucket.interest += amount
    full = months[:FULL_MONTHS]
    return Income(
        months=months,
        trailing_dividends=sum((m.dividends for m in full), ZERO),
        trailing_interest=sum((m.interest for m in full), ZERO),
        unconverted=unconverted,
    )
