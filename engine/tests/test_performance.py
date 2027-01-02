"""Time-weighted and money-weighted returns (fireplan_engine.performance)."""

from __future__ import annotations

import math

import pytest
from fireplan_engine.performance import (
    annualise,
    money_weighted_flows,
    period_returns,
    time_weighted,
    xirr,
)


def test_twr_without_flows_is_the_value_change() -> None:
    assert time_weighted([100, 105, 110], [0, 0, 0]) == pytest.approx(0.10)


def test_twr_ignores_the_size_and_timing_of_flows() -> None:
    # +10 % on day 1, then a big deposit, then +10 % again: TWR is 21 % whatever the deposit.
    values = [100.0, 110.0, 1210.0]
    flows = [0.0, 0.0, 990.0]  # deposited at the start of day 2, then grew 10 %
    assert time_weighted(values, flows) == pytest.approx(0.21)


def test_twr_since_inception_starts_from_the_first_flow() -> None:
    # Opened with 1,000 on day 1 (start-of-day flow), worth 1,050 that evening.
    assert time_weighted([0, 1050], [0, 1000]) == pytest.approx(0.05)


def test_twr_skips_days_without_capital() -> None:
    # Fully withdrawn on day 2, re-funded on day 4.
    values = [100.0, 110.0, 0.0, 0.0, 220.0]
    flows = [0.0, 0.0, -110.0, 0.0, 200.0]
    assert time_weighted(values, flows) == pytest.approx(1.10 * 1.10 - 1)


def test_twr_is_none_when_nothing_was_invested() -> None:
    assert time_weighted([0, 0, 0], [0, 0, 0]) is None
    assert time_weighted([0], [0]) is None


def test_twr_rejects_mismatched_lengths() -> None:
    with pytest.raises(ValueError):
        time_weighted([1, 2], [0])


def test_xirr_of_a_single_year_doubling() -> None:
    assert xirr([(0, -100.0), (365, 200.0)]) == pytest.approx(1.0)


def test_xirr_matches_a_spreadsheet_example() -> None:
    # The classic XIRR example (flows on 2008-01-01, 03-01, 10-30, 2009-02-15, 04-01):
    # Excel and LibreOffice give 0.373362535.
    flows = [(0, -10000.0), (60, 2750.0), (303, 4250.0), (411, 3250.0), (456, 2750.0)]
    assert xirr(flows) == pytest.approx(0.373362535, abs=1e-8)


def test_xirr_handles_losses() -> None:
    assert xirr([(0, -100.0), (365, 50.0)]) == pytest.approx(-0.5)


def test_xirr_none_without_a_sign_change_or_time() -> None:
    assert xirr([(0, -100.0), (365, -5.0)]) is None
    assert xirr([(0, 100.0)]) is None
    assert xirr([(3, -100.0), (3, 110.0)]) is None
    assert xirr([]) is None


def test_xirr_near_total_loss() -> None:
    assert xirr([(0, -100.0), (365, 0.01)]) == pytest.approx(-0.9999)
    # Beyond the search range (a loss of more than 99.9999 % a year): no answer.
    assert xirr([(0, -100.0), (365, 1e-9)]) is None


def test_money_weighted_flows_sign_and_timing() -> None:
    values = [100.0, 110.0, 160.0]
    flows = [0.0, 0.0, 50.0]
    assert money_weighted_flows(values, flows) == [(0, -100.0), (1, -50.0), (2, 160.0)]
    assert money_weighted_flows([], []) == []


def test_period_returns_short_period_is_not_annualised() -> None:
    values = [100.0] + [100.0] * 29 + [110.0]
    flows = [0.0] * 31
    r = period_returns(values, flows)
    assert not r.annualised
    assert r.twr == pytest.approx(0.10)
    assert r.mwr == pytest.approx(0.10)


def test_period_returns_long_period_is_annualised() -> None:
    days = 730
    daily = 1.21 ** (1 / days)
    values = [100.0 * daily**t for t in range(days + 1)]
    r = period_returns(values, [0.0] * (days + 1))
    assert r.annualised
    assert r.twr == pytest.approx(0.10, rel=1e-9)
    # Without flows, money-weighted equals time-weighted.
    assert r.mwr == pytest.approx(0.10, rel=1e-6)


def test_period_returns_mwr_weights_by_money() -> None:
    # Small pot doubles, then a big deposit loses 10 %: TWR positive, MWR negative.
    values = [100.0, 200.0, 900.0]
    flows = [0.0, 0.0, 800.0]
    r = period_returns(values, flows)
    assert r.twr == pytest.approx(2.0 * 0.9 - 1)
    assert r.mwr is not None and r.mwr < 0


def test_period_returns_of_an_empty_period() -> None:
    r = period_returns([100.0], [0.0])
    assert r.twr is None and r.mwr is None


def test_annualise() -> None:
    assert annualise(0.21, 730) == pytest.approx(0.10)
    assert annualise(-1.0, 100) == -1.0
    assert math.isclose(annualise(0.0, 10), 0.0)
    with pytest.raises(ValueError):
        annualise(0.1, 0)
