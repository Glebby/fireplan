"""UK rules (simplified, decision 21). Parameters are versioned; see docs/assumptions.md.

Income tax is turned into a marginal schedule on *gross* income: the personal allowance and its
taper are folded in, so the engine can gross up withdrawals with one interpolation.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date

from fireplan_engine.jurisdiction.base import CapitalGainsRules, Schedule, YearRules
from fireplan_engine.model import TaxRegion


@dataclass(frozen=True, slots=True)
class Indexed:
    """A nominal amount, frozen up to and including `frozen_through` (a tax year), then CPI-linked.

    `frozen_through=None` means never indexed (fixed in cash terms, so it erodes in real terms).
    """

    amount: float
    frozen_through: int | None

    def real(self, tax_year: int, base_tax_year: int, cpi: float) -> float:
        indexed_years = 0 if self.frozen_through is None else max(0, tax_year - self.frozen_through)
        return self.amount * (1 + cpi) ** (indexed_years - (tax_year - base_tax_year))


@dataclass(frozen=True, slots=True)
class Band:
    """A rate that starts at `start` of *taxable* income (income above the personal allowance)."""

    start: Indexed
    rate: float


@dataclass(frozen=True, slots=True)
class UKParameters:
    as_of: date
    tax_year: int  # the tax year the nominal amounts below are for
    personal_allowance: Indexed
    taper_threshold: Indexed  # allowance falls by £1 per £2 of income above this
    bands: dict[TaxRegion, tuple[Band, ...]]
    # Index into `bands[region]` of the first band above the "basic" level the heuristic fills.
    higher_band_index: dict[TaxRegion, int]
    ni_primary_threshold: Indexed
    ni_upper_limit: Indexed
    ni_main_rate: float
    ni_upper_rate: float
    cgt_annual_exempt: Indexed
    cgt_lower_rate: float
    cgt_higher_rate: float
    lump_sum_allowance: Indexed
    pension_tax_free_fraction: float
    nmpa_rise_date: date  # normal minimum pension age rises 55 -> 57
    lisa_access_age_years: int


# Sources: docs/assumptions.md, section "UK rules" (verified 2026-12-21).
UK_2026_27 = UKParameters(
    as_of=date(2026, 12, 21),
    tax_year=2026,
    # Frozen to 2030-31 (FA 2021 s5 as amended by FA 2026 s10), then CPI (ITA 2007 s57).
    personal_allowance=Indexed(12_570, frozen_through=2030),
    taper_threshold=Indexed(100_000, frozen_through=None),
    bands={
        TaxRegion.RUK: (
            Band(Indexed(0, None), 0.20),
            Band(Indexed(37_700, frozen_through=2030), 0.40),
            Band(Indexed(125_140, frozen_through=None), 0.45),
        ),
        # Scottish Rate Resolution 2026-27. Starter and basic limits have been uprated by CPI;
        # the higher and advanced thresholds are frozen in cash terms until 2028-29.
        TaxRegion.SCOTLAND: (
            Band(Indexed(0, None), 0.19),
            Band(Indexed(3_967, frozen_through=2026), 0.20),
            Band(Indexed(16_956, frozen_through=2026), 0.21),
            Band(Indexed(31_092, frozen_through=2028), 0.42),
            Band(Indexed(62_430, frozen_through=2028), 0.45),
            Band(Indexed(125_140, frozen_through=None), 0.48),
        ),
    },
    higher_band_index={TaxRegion.RUK: 1, TaxRegion.SCOTLAND: 3},
    ni_primary_threshold=Indexed(12_570, frozen_through=2030),
    ni_upper_limit=Indexed(50_270, frozen_through=2030),
    ni_main_rate=0.08,
    ni_upper_rate=0.02,
    cgt_annual_exempt=Indexed(3_000, frozen_through=None),
    cgt_lower_rate=0.18,
    cgt_higher_rate=0.24,
    lump_sum_allowance=Indexed(268_275, frozen_through=None),
    pension_tax_free_fraction=0.25,
    nmpa_rise_date=date(2028, 4, 6),
    lisa_access_age_years=60,
)


def _add_years(d: date, years: int) -> date:
    y = d.year + years
    return date(y, d.month, min(d.day, calendar.monthrange(y, d.month)[1]))


def _add_months(d: date, months: int) -> date:
    idx = d.year * 12 + d.month - 1 + months
    y, m = divmod(idx, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


# Pensions Act 1995 Sch 4 Table 4: people born 6 Apr 1977 - 5 Apr 1978 reach SPA on fixed dates.
_SPA_TABLE_4 = (
    date(2044, 5, 6),
    date(2044, 7, 6),
    date(2044, 9, 6),
    date(2044, 11, 6),
    date(2045, 1, 6),
    date(2045, 3, 6),
    date(2045, 5, 6),
    date(2045, 7, 6),
    date(2045, 9, 6),
    date(2045, 11, 6),
    date(2046, 1, 6),
    date(2046, 3, 6),
)


def _months_since_6th(start: date, d: date) -> int:
    """Whole "6th-to-5th" months from `start` (a 6th of a month) to `d`."""
    n = (d.year - start.year) * 12 + d.month - start.month
    return n if d.day >= 6 else n - 1


class UK:
    """`Jurisdiction` for the United Kingdom."""

    code = "UK"
    tax_year_first_month = 4

    def __init__(self, params: UKParameters = UK_2026_27) -> None:
        self.params = params
        self.pension_tax_free_fraction = params.pension_tax_free_fraction
        self.lisa_access_age_years = params.lisa_access_age_years
        self._rules: dict[tuple[TaxRegion, int, int, float], YearRules] = {}

    # --- ages ---------------------------------------------------------------------------

    def state_pension_date(self, birth_date: date) -> date:
        """State Pension age under current legislation (Pensions Act 1995 Sch 4, as amended)."""
        if birth_date < date(1960, 4, 6):
            # Born 6 Oct 1954 - 5 Apr 1960: 66. Earlier cohorts are long past SPA.
            return _add_years(birth_date, 66)
        if birth_date < date(1961, 3, 6):
            # Table 3: 66 years and N months, N = 1 .. 11 by birth month (6th to 5th).
            n = _months_since_6th(date(1960, 4, 6), birth_date) + 1
            return _add_months(_add_years(birth_date, 66), n)
        if birth_date < date(1977, 4, 6):
            return _add_years(birth_date, 67)
        if birth_date < date(1978, 4, 6):
            return _SPA_TABLE_4[_months_since_6th(date(1977, 4, 6), birth_date)]
        return _add_years(birth_date, 68)

    def pension_access_date(self, birth_date: date) -> date:
        """Earliest uninterrupted access to private pensions (normal minimum pension age).

        55 before 6 April 2028, 57 from then. People who turn 55 before that date but are under
        57 on it would lose access until 57; we use 57 for them (conservative).
        """
        at_55 = _add_years(birth_date, 55)
        at_57 = _add_years(birth_date, 57)
        return at_55 if at_57 < self.params.nmpa_rise_date else at_57

    # --- tax ----------------------------------------------------------------------------

    def year_rules(
        self, region: TaxRegion, tax_year: int, base_tax_year: int, cpi: float
    ) -> YearRules:
        key = (region, tax_year, base_tax_year, cpi)
        rules = self._rules.get(key)
        if rules is None:
            rules = _year_rules(self.params, *key)
            self._rules[key] = rules
        return rules


def _year_rules(
    p: UKParameters, region: TaxRegion, tax_year: int, base_tax_year: int, cpi: float
) -> YearRules:
    def real(x: Indexed) -> float:
        return x.real(tax_year, base_tax_year, cpi)

    pa = real(p.personal_allowance)
    taper = real(p.taper_threshold)
    bands = p.bands[region]
    starts = [real(b.start) for b in bands]
    rates = [b.rate for b in bands]
    income_tax = _gross_schedule(pa, taper, starts, rates)

    higher = p.higher_band_index[region]
    basic_top = pa + starts[higher]
    ruk = p.bands[TaxRegion.RUK]
    ruk_basic_top = pa + real(ruk[p.higher_band_index[TaxRegion.RUK]].start)

    ni = Schedule(
        (0.0, real(p.ni_primary_threshold), real(p.ni_upper_limit)),
        (0.0, p.ni_main_rate, p.ni_upper_rate),
    )
    return YearRules(
        income_tax=income_tax,
        employment_ni=ni,
        pension_fill_levels=(pa, min(basic_top, taper)),
        # CGT is reserved: Scottish taxpayers use the UK basic-rate band.
        capital_gains=CapitalGainsRules(
            annual_exempt=real(p.cgt_annual_exempt),
            lower_rate=p.cgt_lower_rate,
            higher_rate=p.cgt_higher_rate,
            basic_band_top=ruk_basic_top,
        ),
        lump_sum_allowance=real(p.lump_sum_allowance),
    )


def _gross_schedule(pa: float, taper: float, starts: list[float], rates: list[float]) -> Schedule:
    """Marginal schedule on gross income, with the allowance and its £1-per-£2 taper folded in."""
    taper_end = taper + 2 * pa

    def taxable(x: float) -> float:
        allowance = max(0.0, pa - max(0.0, x - taper) / 2)
        return max(0.0, x - allowance)

    def gross_for_taxable(t: float) -> list[float]:
        # taxable(x) is piecewise linear in x: x - pa below the taper, 1.5x - pa - taper/2 within
        # it, x above it. Return each solution that lies in its own region.
        out = []
        if pa <= t + pa <= taper:
            out.append(t + pa)
        x = (t + pa + taper / 2) / 1.5
        if taper < x < taper_end:
            out.append(x)
        if t >= taper_end:
            # Above the taper, taxable equals gross: this region starts at t = taper - pa.
            out.append(t)
        return out

    def tax(x: float) -> float:
        ti = taxable(x)
        total = 0.0
        for i, rate in enumerate(rates):
            lo = starts[i]
            hi = starts[i + 1] if i + 1 < len(starts) else float("inf")
            if ti <= lo:
                break
            total += rate * (min(ti, hi) - lo)
        return total

    points = {0.0, pa, taper, taper_end}
    for s in starts:
        # A taxable limit can sit in two regions; the gross level is the highest candidate (the
        # taper one is at most a rounding hair above the no-allowance one).
        candidates = [g for g in gross_for_taxable(s) if taxable(g) >= s - 1e-9]
        if candidates:
            points.add(max(candidates))
    xs = sorted(points)
    thresholds: list[float] = []
    marginal: list[float] = []
    for lo, hi in zip(xs, [*xs[1:], None], strict=True):
        # Sample the marginal rate at the midpoint of each band, and the top band at twice its
        # start (both regions above it are linear).
        mid = (lo + hi) / 2 if hi is not None else lo * 2 + 1
        step = mid - lo
        rate = round((tax(mid) - tax(lo)) / step, 10)
        if marginal and abs(marginal[-1] - rate) < 1e-12:
            continue
        thresholds.append(lo)
        marginal.append(rate)
    return Schedule(tuple(thresholds), tuple(marginal))
