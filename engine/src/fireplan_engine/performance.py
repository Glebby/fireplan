"""Investment performance: time-weighted and money-weighted (XIRR) returns.

Pure float maths (ADR 0002: floats only in the engine). The backend passes a daily series of
values and external flows in the base currency and formats the rates it gets back.

Conventions (ADR 0010):
- A series has one entry per calendar day. ``values[0]`` is the value at the end of the day before
  the period starts (0 for "since inception"); ``flows[0]`` is ignored.
- A flow is money or units entering (+) or leaving (-) the selection. It counts at the **start**
  of its day, so the day's return is ``values[t] / (values[t-1] + flows[t]) - 1``.
- Days whose opening capital (``values[t-1] + flows[t]``) is below ``min_capital`` are skipped:
  nothing was invested, so there's no return to link. This also stops dust left after a full
  withdrawal from blowing up the chain.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

DAYS_PER_YEAR = 365.0
MIN_CAPITAL = 1.0  # base-currency units


@dataclass(frozen=True)
class Returns:
    """Returns over one period. Rates are per period when ``annualised`` is false, per year
    otherwise. None when there's nothing to measure (no capital, or no sign change for XIRR)."""

    twr: float | None
    mwr: float | None
    annualised: bool


def time_weighted(
    values: Sequence[float], flows: Sequence[float], *, min_capital: float = MIN_CAPITAL
) -> float | None:
    """Cumulative time-weighted return over the series (0.1 = +10 %). None when no day had
    capital invested."""
    _check(values, flows)
    growth = 1.0
    linked = False
    for t in range(1, len(values)):
        capital = values[t - 1] + flows[t]
        if capital < min_capital:
            continue
        growth *= values[t] / capital
        linked = True
    return growth - 1.0 if linked else None


def money_weighted_flows(
    values: Sequence[float], flows: Sequence[float]
) -> list[tuple[int, float]]:
    """Investor cash flows as (day offset, amount): the opening value and each contribution are
    paid in (negative), withdrawals and the closing value are received (positive)."""
    _check(values, flows)
    if not values:
        return []
    out: list[tuple[int, float]] = []
    if values[0]:
        out.append((0, -values[0]))
    for t in range(1, len(values)):
        if flows[t]:
            # A flow counts at the start of its day, i.e. the end of the previous one.
            out.append((t - 1, -flows[t]))
    last = len(values) - 1
    if values[last]:
        out.append((last, values[last]))
    return out


def xirr(
    cashflows: Sequence[tuple[int, float]],
    *,
    period_days: float = DAYS_PER_YEAR,
    tol: float = 1e-12,
    max_iter: int = 300,
) -> float | None:
    """Rate r per ``period_days`` with sum(amount * (1 + r) ** -(day / period_days)) = 0.

    Found by bisection on log(1 + r) over r in (-0.999999, 1e6). None when the flows don't
    change sign, span no time, or no root is bracketed."""
    if not any(a > 0 for _, a in cashflows) or not any(a < 0 for _, a in cashflows):
        return None
    if max(d for d, _ in cashflows) == min(d for d, _ in cashflows):
        return None

    def npv(log_growth: float) -> float:
        return sum(a * math.exp(-log_growth * d / period_days) for d, a in cashflows)

    a, b = math.log(1e-6), math.log1p(1e6)
    try:
        fa, fb = npv(a), npv(b)
        if fa == 0:
            return math.expm1(a)
        if fb == 0:
            return math.expm1(b)
        if (fa > 0) == (fb > 0):
            return None
        for _ in range(max_iter):
            m = (a + b) / 2
            fm = npv(m)
            if fm == 0 or (b - a) / 2 < tol:
                return math.expm1(m)
            if (fm > 0) == (fa > 0):
                a, fa = m, fm
            else:
                b = m
    except OverflowError:
        return None
    return math.expm1((a + b) / 2)


def period_returns(
    values: Sequence[float], flows: Sequence[float], *, min_capital: float = MIN_CAPITAL
) -> Returns:
    """TWR and money-weighted return over a daily series. Periods longer than a year (366 days)
    are annualised; shorter ones are reported as the return over the period, because
    annualising a few weeks' return gives meaningless numbers."""
    _check(values, flows)
    days = len(values) - 1
    if days <= 0:
        return Returns(None, None, annualised=False)
    annualised = days > 366
    twr = time_weighted(values, flows, min_capital=min_capital)
    cashflows = money_weighted_flows(values, flows)
    mwr = xirr(cashflows, period_days=DAYS_PER_YEAR if annualised else float(days))
    if twr is not None and annualised:
        twr = annualise(twr, days)
    return Returns(twr, mwr, annualised)


def annualise(cumulative: float, days: int) -> float:
    """Annual rate equivalent to a cumulative return over ``days``."""
    if days <= 0:
        raise ValueError("days must be positive")
    if cumulative <= -1.0:
        return -1.0
    return float((1.0 + cumulative) ** (DAYS_PER_YEAR / days) - 1.0)


def _check(values: Sequence[float], flows: Sequence[float]) -> None:
    if len(values) != len(flows):
        raise ValueError("values and flows must have the same length")
