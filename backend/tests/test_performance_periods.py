"""Standard return periods over the summed daily valuations (fireplan.portfolio.performance)."""

from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import Decimal

from fireplan.portfolio.performance import (
    Period,
    _rate,
    period_base_day,
    returns_for,
    totals_by_day,
)


def _rows(
    start: date, values: list[str], contributions: list[str]
) -> list[tuple[date, Decimal, Decimal, bool]]:
    return [
        (start + timedelta(days=i), Decimal(v), Decimal(c), False)
        for i, (v, c) in enumerate(zip(values, contributions, strict=True))
    ]


def test_totals_sum_accounts_and_fill_gaps() -> None:
    d = date(2025, 3, 1)
    rows = [
        (d, Decimal(100), Decimal(100), False),
        (d, Decimal(50), Decimal(40), True),
        # no rows on 2 March
        (d + timedelta(days=2), Decimal(160), Decimal(140), False),
    ]
    totals = totals_by_day(rows)
    assert [(t.day.day, t.value, t.net_contributions, t.estimated) for t in totals] == [
        (1, Decimal(150), Decimal(140), True),
        (2, Decimal(0), Decimal(140), False),
        (3, Decimal(160), Decimal(140), False),
    ]
    assert totals_by_day([]) == []


def test_period_base_days() -> None:
    end, first = date(2028, 2, 29), date(2020, 6, 1)
    assert period_base_day(Period.YTD, end, first) == date(2027, 12, 31)
    assert period_base_day(Period.Y1, end, first) == date(2027, 2, 28)
    assert period_base_day(Period.Y3, end, first) == date(2025, 2, 28)
    assert period_base_day(Period.Y5, end, first) == date(2023, 2, 28)
    assert period_base_day(Period.ALL, end, first) == date(2020, 5, 31)


def test_only_periods_the_history_covers() -> None:
    start = date(2024, 6, 1)
    days = (date(2025, 9, 30) - start).days + 1
    totals = totals_by_day(_rows(start, ["1000"] * days, ["1000"] * days))
    periods = [r.period for r in returns_for(totals)]
    assert periods == [Period.YTD, Period.Y1, Period.ALL]
    assert returns_for([]) == []


def test_flows_gain_and_rates() -> None:
    # 1,000 in on 1 Jan, worth 1,100 on the 2nd, 500 more in on the 3rd, worth 1,650 that day.
    start = date(2025, 1, 1)
    totals = totals_by_day(_rows(start, ["1000", "1100", "1650"], ["1000", "1000", "1500"]))
    by_period = {r.period: r for r in returns_for(totals)}
    since = by_period[Period.ALL]
    assert since.start == start and since.end == date(2025, 1, 3)
    assert since.start_value == 0 and since.end_value == Decimal(1650)
    assert since.net_flows == Decimal(1500) and since.gain == Decimal(150)
    # Day 2: +10 %; day 3: 1,650 / (1,100 + 500) = +3.125 %.
    assert since.twr == Decimal("0.134375")
    assert since.mwr is not None and Decimal(0) < since.mwr < since.twr
    assert not since.annualised
    assert by_period[Period.YTD] == since.__class__(**{**since.__dict__, "period": Period.YTD})


def test_an_account_opening_mid_period_counts_as_a_flow() -> None:
    # Account A from 1 Jan; account B opens on 3 Jan with 500 (absent on the base day).
    start = date(2025, 1, 1)
    rows = _rows(start, ["1000", "1010", "1020"], ["1000", "1000", "1000"])
    rows += [(date(2025, 1, 3), Decimal(500), Decimal(500), False)]
    since = {r.period: r for r in returns_for(totals_by_day(rows))}[Period.ALL]
    assert since.net_flows == Decimal(1500)
    assert since.gain == Decimal(20)
    # Day 3: 1,520 / (1,010 + 500): B's opening isn't growth.
    assert since.twr is not None
    assert abs(since.twr - Decimal(1.01 * 1520 / 1510 - 1)) < Decimal("0.000001")


def test_a_transfer_between_selected_accounts_cancels_out() -> None:
    # 300 moves from A to B on 2 Jan: each account's contributions change, the sum doesn't.
    d = date(2025, 1, 1)
    rows = [
        (d, Decimal(1000), Decimal(1000), False),
        (d, Decimal(500), Decimal(500), False),
        (d + timedelta(days=1), Decimal(700), Decimal(700), False),
        (d + timedelta(days=1), Decimal(800), Decimal(800), False),
    ]
    since = {r.period: r for r in returns_for(totals_by_day(rows))}[Period.ALL]
    assert since.net_flows == Decimal(1500) and since.gain == 0
    assert since.twr == 0


def test_estimated_days_flag_the_period() -> None:
    d = date(2025, 1, 1)
    rows = _rows(d, ["100", "101", "102"], ["100", "100", "100"])
    rows[1] = (rows[1][0], rows[1][1], rows[1][2], True)
    by_period = {r.period: r for r in returns_for(totals_by_day(rows))}
    assert by_period[Period.ALL].estimated


def test_unusable_rates_become_null() -> None:
    assert _rate(math.inf) is None
    assert _rate(math.nan) is None
    assert _rate(2e6) is None
    assert _rate(-0.1234567) == Decimal("-0.123457")


def test_long_history_is_annualised() -> None:
    start = date(2019, 1, 1)
    end = date(2025, 12, 31)
    n = (end - start).days + 1
    # Opening 1,000 on day 1, then growing 5 % a year compounded daily.
    daily = Decimal("1.05") ** (Decimal(1) / Decimal(365))
    values = [str((Decimal(1000) * daily**i).quantize(Decimal("0.000001"))) for i in range(n)]
    totals = totals_by_day(_rows(start, values, ["1000"] * n))
    by_period = {r.period: r for r in returns_for(totals)}
    assert set(by_period) == set(Period)
    for period in (Period.Y3, Period.Y5, Period.ALL):
        r = by_period[period]
        assert r.annualised
        assert r.twr is not None and abs(r.twr - Decimal("0.05")) < Decimal("0.0001")
        assert r.mwr is not None and abs(r.mwr - Decimal("0.05")) < Decimal("0.0001")
    assert not by_period[Period.Y1].annualised
