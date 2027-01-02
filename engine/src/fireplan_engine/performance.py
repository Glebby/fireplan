"""Investment performance: time-weighted and money-weighted (XIRR) returns.

Pure float maths (ADR 0002: floats only in the engine). The backend passes a daily series of
values and external flows in the base currency and formats the rates it gets back.

Conventions (ADR 0010):
- A series has one entry per calendar day. ``values[0]`` is the value at the end of the day before
  the period starts (0 for "since inception"); ``flows[0]`` is ignored.
- A flow is money or units entering (+) or leaving (-) the selection (the day's net). Money in
  counts at the **start** of its day and money out at the **end**, so a day's return is
  ``(values[t] - out[t]) / (values[t-1] + in[t]) - 1``. A full exit is then valued against the
  previous close, not left as a zero.
- Days whose opening capital is below ``min_capital`` or ``RELATIVE_FLOOR`` of the highest value
  so far are skipped: nothing (or only dust) was invested, so there's no return to link. This
  stops dust left after a withdrawal, or a placeholder valuation, from blowing up the chain.
- A day flagged in ``gaps`` (its value may be missing, e.g. no exchange rate yet) and valued at
  exactly 0 without money leaving is bridged: the next valued day links to the last one. An
  unflagged 0 is a real loss. New money arriving while effectively out resets the floor's
  scale, so a small re-funding after an exit counts.
- A negative value (an overdrawn account) makes the TWR undefined: None.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

DAYS_PER_YEAR = 365.0
MIN_CAPITAL = 1.0  # base-currency units
RELATIVE_FLOOR = 1e-3  # of the highest value so far
REFUND_MULTIPLE = 10.0  # new money this many times what's left restarts the floor's scale
MAX_RATE = 1e6  # rates beyond +100,000,000 % are reported as unknown


@dataclass(frozen=True)
class Returns:
    """Returns over one period. Rates are per period when ``annualised`` is false, per year
    otherwise. None when there's nothing to measure (no capital, or no sign change for XIRR)."""

    twr: float | None
    mwr: float | None
    annualised: bool


def time_weighted(
    values: Sequence[float],
    flows: Sequence[float],
    *,
    gaps: Sequence[bool] | None = None,
    min_capital: float = MIN_CAPITAL,
) -> float | None:
    """Cumulative time-weighted return over the series (0.1 = +10 %). None when no day had
    capital invested, a value was negative, or the result isn't a usable number. ``gaps`` marks
    days whose value may be missing (estimated); only those are bridged when valued at 0."""
    _check(values, flows)
    if gaps is not None and len(gaps) != len(values):
        raise ValueError("gaps must have the same length as values")
    if not values:
        return None
    growth = 1.0
    linked = False
    prev = values[0]
    pending = 0.0  # money in during a bridged gap
    peak = max(prev, 0.0)
    for t in range(1, len(values)):
        value, flow = values[t], flows[t]
        money_in, money_out = max(flow, 0.0), min(flow, 0.0)
        capital = prev + pending + money_in
        if value < 0:
            return None
        left = prev + pending
        if (
            left < RELATIVE_FLOOR * peak
            and money_in >= min_capital
            and money_in >= REFUND_MULTIPLE * max(left, 0.0)
        ):
            # Material new money while (effectively) out: a fresh start, judged on its own
            # scale. Growth on leftover dust, or pennies added to it, stays skipped.
            peak = 0.0
        if capital < max(min_capital, RELATIVE_FLOOR * peak):
            prev, pending = value, 0.0
            peak = max(peak, value)
            continue
        # value < 0 returned above, so value <= 0 means exactly 0; flow >= 0 means no money out.
        if value <= 0.0 and flow >= 0.0 and gaps is not None and gaps[t]:
            pending += money_in  # gap: bridge to the next valued day
            continue
        growth *= (value - money_out) / capital
        linked = True
        prev, pending = value, 0.0
        peak = max(peak, value)
    if not linked or not math.isfinite(growth):
        return None
    return growth - 1.0


def money_weighted_flows(
    values: Sequence[float], flows: Sequence[float]
) -> list[tuple[int, float]]:
    """Investor cash flows as (day offset, amount): the opening value and each contribution are
    paid in (negative), withdrawals and the closing value are received (positive). Money in is
    dated at the start of its day (the previous day's close), money out at the end of its day."""
    _check(values, flows)
    if not values:
        return []
    out: list[tuple[int, float]] = []
    if values[0]:
        out.append((0, -values[0]))
    for t in range(1, len(values)):
        if flows[t] > 0:
            out.append((t - 1, -flows[t]))
        elif flows[t] < 0:
            out.append((t, -flows[t]))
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
        if fa * fb > 0:
            return None  # no sign change: no root in range
        for _ in range(max_iter):
            m = (a + b) / 2
            if (b - a) / 2 < tol:
                return math.expm1(m)
            fm = npv(m)
            if (fm > 0) == (fa > 0):
                a, fa = m, fm
            else:
                b = m
    except OverflowError:
        return None
    return math.expm1((a + b) / 2)


def period_returns(
    values: Sequence[float],
    flows: Sequence[float],
    *,
    gaps: Sequence[bool] | None = None,
    min_capital: float = MIN_CAPITAL,
) -> Returns:
    """TWR and money-weighted return over a daily series. Periods longer than a year (366 days)
    are annualised; shorter ones are reported as the return over the period, because
    annualising a few weeks' return gives meaningless numbers."""
    _check(values, flows)
    days = len(values) - 1
    if days <= 0:
        return Returns(None, None, annualised=False)
    annualised = days > 366
    twr = time_weighted(values, flows, gaps=gaps, min_capital=min_capital)
    cashflows = money_weighted_flows(values, flows)
    mwr = xirr(cashflows, period_days=DAYS_PER_YEAR if annualised else float(days))
    if twr is not None and annualised:
        twr = annualise(twr, days)
    return Returns(_usable(twr), _usable(mwr), annualised)


def _usable(rate: float | None) -> float | None:
    """None for rates that aren't finite or are beyond MAX_RATE either way."""
    if rate is None or not math.isfinite(rate) or abs(rate) > MAX_RATE:
        return None
    return rate


def annualise(cumulative: float, days: int) -> float:
    """Annual rate equivalent to a cumulative return over ``days`` (inf if it overflows)."""
    if days <= 0:
        raise ValueError("days must be positive")
    if cumulative <= -1.0:
        return -1.0
    try:
        return float((1.0 + cumulative) ** (DAYS_PER_YEAR / days) - 1.0)
    except OverflowError:
        return math.inf


def _check(values: Sequence[float], flows: Sequence[float]) -> None:
    if len(values) != len(flows):
        raise ValueError("values and flows must have the same length")
