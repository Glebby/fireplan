from __future__ import annotations

from datetime import date

import pytest
from fireplan_engine.jurisdiction.uk import UK, UK_2026_27
from fireplan_engine.model import TaxRegion

UK_JUR = UK()


def rules(region: TaxRegion = TaxRegion.RUK, tax_year: int = 2026, cpi: float = 0.025):
    return UK_JUR.year_rules(region, tax_year, 2026, cpi)


def test_2026_27_rest_of_uk_tax() -> None:
    r = rules()
    assert r.income_tax.tax(0.0) == pytest.approx(0.0)
    assert r.income_tax.tax(12_570.0) == pytest.approx(0.0)
    assert r.income_tax.tax(12_570.0 + 1000) == pytest.approx(200.0)
    assert r.income_tax.tax(50_270.0) == pytest.approx(7_540.0)
    assert r.income_tax.tax(100_000.0) == pytest.approx(27_432.0)
    assert r.income_tax.tax(125_140.0) == pytest.approx(42_516.0)
    # Taper band marginal rate is 60 %, then 45 % above.
    assert r.income_tax.tax(110_000.0) - r.income_tax.tax(109_999.0) == pytest.approx(0.6)
    assert r.income_tax.tax(130_000.0) - r.income_tax.tax(129_999.0) == pytest.approx(0.45)
    assert r.pension_fill_levels == pytest.approx((12_570.0, 50_270.0))


def test_2026_27_scotland_tax() -> None:
    r = rules(TaxRegion.SCOTLAND)
    assert r.income_tax.tax(12_570.0) == pytest.approx(0.0)
    assert r.income_tax.tax(12_570.0 + 3_967) == pytest.approx(0.19 * 3_967)
    assert r.income_tax.tax(50_270.0) == pytest.approx(9_095.45)
    # The higher rate begins at the start of the Scottish higher band.
    assert r.pension_fill_levels[0] == pytest.approx(12_570.0)
    assert r.pension_fill_levels[1] == pytest.approx(12_570.0 + 31_092.0)


def test_ni_and_cgt() -> None:
    r = rules()
    assert r.employment_ni.tax(12_570.0) == pytest.approx(0.0)
    assert r.employment_ni.tax(50_270.0) == pytest.approx(0.08 * (50_270 - 12_570))
    assert r.employment_ni.tax(60_270.0) == pytest.approx(0.08 * (50_270 - 12_570) + 0.02 * 10_000)
    assert r.capital_gains.annual_exempt == pytest.approx(3_000.0)
    assert r.capital_gains.lower_rate == pytest.approx(0.18)
    assert r.capital_gains.higher_rate == pytest.approx(0.24)
    assert r.capital_gains.basic_band_top == pytest.approx(50_270.0)
    assert r.lump_sum_allowance == pytest.approx(268_275.0)


def test_thresholds_frozen_then_indexed() -> None:
    r2032 = rules(tax_year=2032)
    # PA and the basic-rate limit are frozen nominally through 2030-31, so by 2032 their real
    # value is lower than in 2026: £12,570 of real income is no longer tax-free.
    assert r2032.income_tax.tax(12_570.0) > 0.0
    assert r2032.pension_fill_levels[0] < 12_570.0
    # Once CPI-linked they stay constant in real terms (here 2032 vs 2036).
    r2036 = rules(tax_year=2036)
    assert r2036.pension_fill_levels[0] == pytest.approx(r2032.pension_fill_levels[0])
    assert r2036.pension_fill_levels[1] == pytest.approx(r2032.pension_fill_levels[1])
    # The £125,140 additional-rate threshold is never indexed, so its real value keeps falling.
    assert r2036.income_tax.thresholds[-1] < r2032.income_tax.thresholds[-1]


def test_indexed_nominal_freeze() -> None:
    # In nominal terms, a frozen threshold at 2031 equals the 2026 amount; in 2026 money it
    # is lower by the accumulated CPI.
    paid_2026 = rules(tax_year=2026).lump_sum_allowance
    paid_2040 = rules(tax_year=2040).lump_sum_allowance
    assert paid_2040 < paid_2026
    assert paid_2040 == pytest.approx(268_275.0 / (1.025**14), rel=1e-3)


def test_state_pension_age_dates() -> None:
    assert UK_JUR.state_pension_date(date(1960, 4, 5)) == date(2026, 4, 5)
    assert UK_JUR.state_pension_date(date(1960, 4, 6)) == date(2026, 5, 6)
    assert UK_JUR.state_pension_date(date(1960, 7, 31)) == date(2026, 11, 30)
    assert UK_JUR.state_pension_date(date(1960, 12, 31)) == date(2027, 9, 30)
    assert UK_JUR.state_pension_date(date(1961, 1, 31)) == date(2027, 11, 30)
    assert UK_JUR.state_pension_date(date(1961, 3, 5)) == date(2028, 2, 5)
    assert UK_JUR.state_pension_date(date(1961, 3, 6)) == date(2028, 3, 6)
    assert UK_JUR.state_pension_date(date(1977, 4, 5)) == date(2044, 4, 5)
    assert UK_JUR.state_pension_date(date(1977, 4, 6)) == date(2044, 5, 6)
    assert UK_JUR.state_pension_date(date(1978, 4, 5)) == date(2046, 3, 6)
    assert UK_JUR.state_pension_date(date(1978, 4, 6)) == date(2046, 4, 6)
    assert UK_JUR.state_pension_date(date(1990, 6, 15)) == date(2058, 6, 15)


def test_pension_access_dates() -> None:
    # Normal minimum pension age: 55 before 6 Apr 2028, 57 from then.
    assert UK_JUR.pension_access_date(date(1971, 4, 5)) == date(2026, 4, 5)
    assert UK_JUR.pension_access_date(date(1971, 4, 6)) == date(2028, 4, 6)
    assert UK_JUR.pension_access_date(date(1973, 4, 5)) == date(2030, 4, 5)
    assert UK_JUR.pension_access_date(date(1973, 4, 6)) == date(2030, 4, 6)
    assert UK_JUR.lisa_access_age_years == 60
    assert UK_JUR.pension_tax_free_fraction == pytest.approx(0.25)
    assert UK_2026_27.tax_year == 2026


def _taxable_income(gross: float) -> tuple[float, float]:
    allowance = max(0.0, 12_570.0 - max(0.0, gross - 100_000.0) / 2.0)
    return max(0.0, gross - allowance), allowance


def _tax_from_taxable_bands(taxable: float, limits: list[float], rates: list[float]) -> float:
    starts = [0.0, *limits]
    expected = 0.0
    for i, rate in enumerate(rates):
        lo = starts[i]
        hi = starts[i + 1] if i + 1 < len(starts) else float("inf")
        expected += rate * max(0.0, min(taxable, hi) - lo)
    return expected


def test_rules_schedule_consistent_with_closed_form() -> None:
    # Check the folded gross schedule matches a direct taxable-income computation.
    for gross in (5_000.0, 20_000.0, 60_000.0, 105_000.0, 150_000.0):
        taxable, _ = _taxable_income(gross)
        expected = _tax_from_taxable_bands(
            taxable, [37_700.0, 125_140.0], UK_2026_27_band_rates(TaxRegion.RUK)
        )
        assert rules(TaxRegion.RUK).income_tax.tax(gross) == pytest.approx(expected, abs=1e-6)
        expected_scot = _tax_from_taxable_bands(
            taxable,
            UK_2026_27_band_starts(TaxRegion.SCOTLAND),
            UK_2026_27_band_rates(TaxRegion.SCOTLAND),
        )
        assert rules(TaxRegion.SCOTLAND).income_tax.tax(gross) == pytest.approx(
            expected_scot, abs=1e-6
        )


def UK_2026_27_band_starts(region: TaxRegion) -> list[float]:
    if region == TaxRegion.RUK:
        return [37_700.0, 125_140.0]
    return [3_967.0, 16_956.0, 31_092.0, 62_430.0, 125_140.0]


def UK_2026_27_band_rates(region: TaxRegion) -> list[float]:
    if region == TaxRegion.RUK:
        return [0.2, 0.4, 0.45]
    return [0.19, 0.2, 0.21, 0.42, 0.45, 0.48]
