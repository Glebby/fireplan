"""The `Jurisdiction` interface (decision 37). Only the UK is implemented in v1."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

import numpy as np
import numpy.typing as npt

from fireplan_engine.model import TaxRegion

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class Schedule:
    """Piecewise-linear tax: `rates[i]` applies to income in `[thresholds[i], thresholds[i+1])`.

    Thresholds are in gross income (allowances and tapers folded in), real terms, ascending,
    starting at 0. The last rate applies without limit.
    """

    thresholds: tuple[float, ...]
    rates: tuple[float, ...]
    t: FloatArray = field(init=False, repr=False)
    r: FloatArray = field(init=False, repr=False)
    cum: FloatArray = field(init=False, repr=False)
    _inv_cache: dict[float, tuple[float, FloatArray, FloatArray, FloatArray, FloatArray]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        t = np.asarray(self.thresholds, dtype=np.float64)
        r = np.asarray(self.rates, dtype=np.float64)
        cum = np.zeros(len(t), dtype=np.float64)
        if len(t) > 1:
            cum[1:] = np.cumsum(r[:-1] * np.diff(t))
        object.__setattr__(self, "t", t)
        object.__setattr__(self, "r", r)
        object.__setattr__(self, "cum", cum)
        object.__setattr__(self, "_inv_cache", {})

    def tax(self, income: float) -> float:
        total = 0.0
        t = self.thresholds
        r = self.rates
        for i, rate in enumerate(r):
            lo = t[i]
            hi = t[i + 1] if i + 1 < len(t) else float("inf")
            if income <= lo:
                break
            total += rate * (min(income, hi) - lo)
        return total

    def tax_array(self, income: FloatArray) -> FloatArray:
        arr = np.asarray(income, dtype=np.float64)
        if arr.size == 0:
            return arr.copy()
        r = self.r
        t = self.t
        n = len(t)
        mx = float(arr.max())
        if mx <= t[0]:
            return np.maximum(arr * r[0], 0.0) if r[0] > 0.0 else np.zeros_like(arr)
        # Only bands up to the highest threshold <= max(income) contribute.
        out: FloatArray | None = arr * r[0] if r[0] > 0.0 else None
        k = int(np.searchsorted(t, mx, side="right"))
        for i in range(1, min(k, n)):
            delta = float(r[i] - r[i - 1])
            if delta == 0.0:
                continue
            tmp = arr - t[i]
            np.maximum(tmp, 0.0, out=tmp)
            tmp *= delta
            if out is None:
                out = tmp
            else:
                out += tmp
        if out is None:
            return np.zeros_like(arr)
        if r[0] > 0.0:
            np.maximum(out, 0.0, out=out)
        return out

    def invert_affine(self, rhs: FloatArray, scale: float) -> FloatArray:
        """Solve `x / scale - tax(x) = rhs` for x (piecewise linear, strictly increasing).

        `scale` is the share of gross that becomes taxable income (e.g. 1 - tax-free fraction).
        Cached per `scale`; UK scales are only `1` and `1 - tax_free_fraction`.
        """
        entry = self._inv_entry(scale)
        _inv, slopes, values, inv_slopes, offsets = entry
        rhs_arr: FloatArray = np.asarray(rhs, dtype=np.float64)
        if rhs_arr.size == 0:
            return rhs_arr.copy()
        n = len(values)
        mx = float(rhs_arr.max())
        k = int(np.searchsorted(values, mx, side="right")) - 1
        if k < 0:
            k = 0
        elif k >= n:
            k = n - 1
        # Fast path: every rhs lies in band k (or band 0, which extrapolates linearly
        # below zero because the first UK rate is zero).
        if k == 0 or float(rhs_arr.min()) >= float(values[k]):
            return np.asarray((rhs_arr - offsets[k]) * inv_slopes[k], dtype=np.float64)
        idx = np.searchsorted(values, rhs_arr, side="right") - 1
        np.clip(idx, 0, n - 1, out=idx)
        return np.asarray(self.t[idx] + (rhs_arr - values[idx]) / slopes[idx], dtype=np.float64)

    def _inv_entry(
        self, scale: float
    ) -> tuple[float, FloatArray, FloatArray, FloatArray, FloatArray]:
        entry = self._inv_cache.get(scale)
        if entry is None:
            inv = 1.0 / scale
            slopes = inv - self.r
            if float(slopes.min()) <= 1e-12:
                raise ValueError("net-income function is not strictly increasing")
            values = self.t * inv - self.cum
            inv_slopes = 1.0 / slopes
            offsets = values - self.t * slopes  # x = (rhs - offsets[k]) * inv_slopes[k]
            entry = (inv, slopes, values, inv_slopes, offsets)
            self._inv_cache[scale] = entry
        return entry

    def invert_scalar(self, rhs: float, scale: float) -> float:
        """Scalar version of `invert_affine` for one income level."""
        _inv, _slopes, values, inv_slopes, offsets = self._inv_entry(scale)
        n = len(values)
        k = int(np.searchsorted(values, rhs, side="right")) - 1
        if k < 0:
            k = 0
        elif k >= n:
            k = n - 1
        return float((rhs - offsets[k]) * inv_slopes[k])


@dataclass(frozen=True, slots=True)
class CapitalGainsRules:
    annual_exempt: float
    lower_rate: float  # on gains within the unused basic-rate band
    higher_rate: float
    basic_band_top: float  # gross income where the higher rate starts


@dataclass(frozen=True, slots=True)
class YearRules:
    """Everything the engine needs for one person in one tax year, in real terms."""

    income_tax: Schedule  # on non-savings income (salary, pensions, other streams)
    employment_ni: Schedule  # employee contributions on earnings, below State Pension age
    # Gross-income levels the drawdown heuristic fills with pension withdrawals, in order
    # (UK: the personal allowance, then the top of the basic-rate band).
    pension_fill_levels: tuple[float, ...]
    capital_gains: CapitalGainsRules
    lump_sum_allowance: float  # real value of the (nominally frozen) allowance in this year


class Jurisdiction(Protocol):
    code: str
    tax_year_first_month: int  # calendar month in which the tax year starts (approximately)
    pension_tax_free_fraction: float  # share of a pension withdrawal that is tax-free
    lisa_access_age_years: int

    def state_pension_date(self, birth_date: date) -> date: ...

    def pension_access_date(self, birth_date: date) -> date: ...

    def year_rules(
        self, region: TaxRegion, tax_year: int, base_tax_year: int, cpi: float
    ) -> YearRules:
        """Rules for `tax_year` (the calendar year it starts in), in `base_tax_year` money."""
        ...
