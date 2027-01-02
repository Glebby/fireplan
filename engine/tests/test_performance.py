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


def test_a_full_exit_on_a_down_day_is_valued_against_the_previous_close() -> None:
    # Worth 10,000, then everything leaves at 9,950 (a -0.5 % day) and the value is 0.
    values = [0.0, 10_000.0, 0.0, 0.0]
    flows = [0.0, 10_000.0, -9_950.0, 0.0]
    assert time_weighted(values, flows) == pytest.approx(-0.005)
    r = period_returns(values, flows)
    assert r.twr == pytest.approx(-0.005)
    # Money-weighted over the 3-day period: -0.5 % earned over the 2 days it was invested.
    assert r.mwr == pytest.approx(0.995**1.5 - 1, abs=1e-9)


def test_a_full_exit_on_an_up_day_keeps_the_gain() -> None:
    values = [0.0, 10_000.0, 0.0]
    flows = [0.0, 10_000.0, -10_100.0]
    assert time_weighted(values, flows) == pytest.approx(0.01)


def test_a_partial_withdrawal_counts_at_the_end_of_the_day() -> None:
    # 1,000 grows 2 % to 1,020 during the day, then 500 is taken out.
    assert time_weighted([1000.0, 520.0], [0.0, -500.0]) == pytest.approx(0.02)


def test_a_flagged_zero_value_is_a_gap_not_a_loss() -> None:
    # Day 2 has no value (e.g. no exchange rate): bridged, day 3 links to day 1.
    values = [1000.0, 1010.0, 0.0, 1030.0]
    flows = [0.0, 0.0, 0.0, 0.0]
    gaps = [False, False, True, False]
    assert time_weighted(values, flows, gaps=gaps) == pytest.approx(0.03)
    # Money paid in during the gap still counts.
    bridged = time_weighted([1000.0, 0.0, 1600.0], [0.0, 500.0, 0.0], gaps=[False, True, False])
    assert bridged == pytest.approx(1600 / 1500 - 1)


def test_an_unflagged_fall_to_zero_is_a_real_loss() -> None:
    values = [10_000.0, 11_000.0, 0.0, 0.0]
    assert time_weighted(values, [0.0] * 4) == pytest.approx(-1.0)


def test_a_small_refunding_after_a_full_exit_counts() -> None:
    values = [500_000.0, 0.0, 400.0, 800.0]
    flows = [0.0, -500_000.0, 400.0, 0.0]
    assert time_weighted(values, flows) == pytest.approx(1.0)


def test_pennies_added_to_dust_dont_restart_the_scale() -> None:
    # 1.20 left after the exit, a 0.50 cash adjustment, then a 300 dividend: still skipped.
    values = [100_000.0, 1.2, 1.7, 301.7]
    flows = [0.0, -99_998.8, 0.5, 0.0]
    twr = time_weighted(values, flows)
    assert twr is not None and abs(twr) < 0.01


def test_a_small_refunding_after_an_exit_that_left_dust_counts() -> None:
    # £5 of cash is left behind after the exit, then £400 comes in and doubles.
    values = [500_000.0, 5.0, 5.0, 405.0, 810.0]
    flows = [0.0, -499_995.0, 0.0, 400.0, 0.0]
    assert time_weighted(values, flows) == pytest.approx(1.0)


def test_dust_doesnt_blow_up_the_chain() -> None:
    # 100,000 withdrawn leaving 1.20 of dust, then a 300 dividend lands on it.
    values = [100_000.0, 1.2, 301.2, 301.2]
    flows = [0.0, -99_998.8, 0.0, 0.0]
    twr = time_weighted(values, flows)
    assert twr is not None and abs(twr) < 0.01


def test_negative_values_make_twr_undefined() -> None:
    assert time_weighted([100.0, -5.0, 100.0], [0.0, 0.0, 0.0]) is None


def test_unusable_rates_are_none() -> None:
    # A placeholder valuation of 2 later set to 500,000 over a short period: no meaningful rate.
    values = [0.0, 2.0] + [500_000.0] * 400
    flows = [0.0, 2.0] + [0.0] * 400
    r = period_returns(values, flows)
    assert r.twr is None or math.isfinite(r.twr)
    assert r.mwr is None or math.isfinite(r.mwr)
    assert annualise(1e300, 1) == math.inf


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
    # Money out is dated at the end of its own day.
    assert money_weighted_flows([100.0, 60.0], [0.0, -50.0]) == [(0, -100.0), (1, 50.0), (1, 60.0)]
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
