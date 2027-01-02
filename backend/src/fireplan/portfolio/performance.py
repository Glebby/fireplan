"""Returns over standard periods for a selection of accounts (ADR 0010).

Built from the materialised daily valuations: each account's cumulative ``net_contributions``
already counts every external flow (deposits, withdrawals, transfers, opening positions, cash
adjustments and, for accounts whose cash isn't tracked yet, trades; ADR 0006/0008), so a day's
flow is the change in the summed contributions. Dividends, interest and fees stay inside the
selection and show up as growth.

Transfers between two selected accounts cancel out in the sum, as they should; a transfer out of
the selection is a withdrawal from it.
"""

from __future__ import annotations

import enum
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from fireplan_engine import period_returns

ZERO = Decimal(0)


class Period(enum.StrEnum):
    YTD = "ytd"
    Y1 = "1y"
    Y3 = "3y"
    Y5 = "5y"
    ALL = "all"


@dataclass(frozen=True)
class DayTotal:
    """Sum over the selected accounts at the end of one day."""

    day: date
    value: Decimal
    net_contributions: Decimal
    estimated: bool


@dataclass(frozen=True)
class PeriodResult:
    period: Period
    start: date  # first day of the period
    end: date
    start_value: Decimal  # at the end of the day before `start`
    end_value: Decimal
    net_flows: Decimal
    gain: Decimal  # end_value - start_value - net_flows
    twr: Decimal | None
    mwr: Decimal | None
    annualised: bool
    estimated: bool


def _years_back(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def period_base_day(period: Period, end: date, first: date) -> date:
    """The day whose closing value the period starts from."""
    match period:
        case Period.YTD:
            return date(end.year - 1, 12, 31)
        case Period.Y1:
            return _years_back(end, 1)
        case Period.Y3:
            return _years_back(end, 3)
        case Period.Y5:
            return _years_back(end, 5)
        case Period.ALL:
            return first - timedelta(days=1)


def totals_by_day(
    rows: Iterable[tuple[date, Decimal, Decimal, bool]],
) -> list[DayTotal]:
    """Sums (day, value, net_contributions, estimated) rows per day and fills any day without
    rows: value 0, contributions carried forward (so a gap doesn't look like a flow)."""
    value: dict[date, Decimal] = {}
    contributions: dict[date, Decimal] = {}
    estimated: dict[date, bool] = {}
    for day, v, c, est in rows:
        value[day] = value.get(day, ZERO) + v
        contributions[day] = contributions.get(day, ZERO) + c
        estimated[day] = estimated.get(day, False) or est
    if not value:
        return []
    out: list[DayTotal] = []
    day, last = min(value), max(value)
    carried = ZERO
    while day <= last:
        carried = contributions.get(day, carried)
        out.append(DayTotal(day, value.get(day, ZERO), carried, estimated.get(day, False)))
        day += timedelta(days=1)
    return out


MAX_RATE = 1e6  # DecimalOut holds at most 14 integer digits; rates beyond this are unknown


def _rate(x: float | None) -> Decimal | None:
    if x is None or not math.isfinite(x) or abs(x) > MAX_RATE:
        return None
    return Decimal(repr(round(x, 6)))


def returns_for(totals: Sequence[DayTotal]) -> list[PeriodResult]:
    """Returns for every standard period the history covers. ``totals`` is consecutive days."""
    if not totals:
        return []
    first, end = totals[0].day, totals[-1].day
    index = {t.day: i for i, t in enumerate(totals)}
    out: list[PeriodResult] = []
    for period in Period:
        base_day = period_base_day(period, end, first)
        if base_day < first - timedelta(days=1) or base_day >= end:
            continue  # not enough history, or an empty period
        start_i = index.get(base_day)
        base_value = totals[start_i].value if start_i is not None else ZERO
        base_contrib = totals[start_i].net_contributions if start_i is not None else ZERO
        window = totals[(start_i + 1 if start_i is not None else 0) :]
        values = [float(base_value)] + [float(t.value) for t in window]
        contribs = [base_contrib] + [t.net_contributions for t in window]
        flows = [0.0] + [float(contribs[i] - contribs[i - 1]) for i in range(1, len(contribs))]
        gaps = [False] + [t.estimated for t in window]
        r = period_returns(values, flows, gaps=gaps)
        net_flows = contribs[-1] - base_contrib
        end_value = totals[-1].value
        out.append(
            PeriodResult(
                period=period,
                start=base_day + timedelta(days=1),
                end=end,
                start_value=base_value,
                end_value=end_value,
                net_flows=net_flows,
                gain=end_value - base_value - net_flows,
                twr=_rate(r.twr),
                mwr=_rate(r.mwr),
                annualised=r.annualised,
                estimated=any(t.estimated for t in window),
            )
        )
    return out
