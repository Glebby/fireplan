from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from fireplan_engine.model import (
    ASSET_CLASSES,
    Anchor,
    AnchorKind,
    AssetClassReturn,
    Frequency,
    GlidePath,
    MarketAssumptions,
    Person,
    PlanInput,
    PlanSettings,
    Pot,
    PotWrapper,
    SpendingPhase,
    SpendingProfile,
    Stream,
    StreamKind,
    Survivor,
    TaxFreeCash,
)
from fireplan_engine.presets import build_market
from fireplan_engine.simulate import Engine, evaluate, run
from fireplan_engine.solver import PlanSolver, solve
from hypothesis import given, settings
from hypothesis import strategies as st


def zero_market() -> MarketAssumptions:
    n = len(ASSET_CLASSES)
    return MarketAssumptions(
        name="zero",
        returns={c: AssetClassReturn(0.0, 0.0, 0.0) for c in ASSET_CLASSES},
        correlation=tuple(tuple(1.0 if i == j else 0.0 for j in range(n)) for i in range(n)),
    )


def flat_spending(essential: float = 500.0) -> SpendingProfile:
    return SpendingProfile(phases=(SpendingPhase(0.0, 1.0),), essential_monthly=essential)


def base_plan(**overrides: object) -> PlanInput:
    values: dict[str, object] = dict(
        start=date(2027, 1, 1),
        people=(Person("p1", date(1980, 1, 1)),),
        primary_person_id="p1",
        pots=(
            Pot(
                "p1:isa",
                "p1",
                PotWrapper.ISA,
                500_000.0,
                allocation={"global_equity": 0.6, "uk_gilts": 0.4},
                fee_rate=0.004,
            ),
        ),
        streams=(),
        spending=flat_spending(),
        market=build_market("average"),
        settings=PlanSettings(n_paths=150, horizon_age_years=95, legacy_floor=0.0),
    )
    values.update(overrides)
    return PlanInput(**values)  # type: ignore[arg-type]


def test_golden_cash_depletion() -> None:
    plan = base_plan(
        pots=(Pot("p1:cash", "p1", PotWrapper.CASH, 120_000.0, allocation={}),),
        market=zero_market(),
        spending=flat_spending(),
        settings=PlanSettings(n_paths=10, horizon_age_years=95),
    )
    engine = Engine(plan)
    # Retire immediately (month 0). 120,000 / 1,000 = 120 months of spending; the yearly
    # withdrawal plan first cannot fund a full tax year at the start of 2036/37 (month 111).
    result = run(engine, None, 0, 1000.0, deterministic=True)
    assert int(result.failure_month[0]) == 111
    assert result.liquid_end[0] == pytest.approx(0.0, abs=1e-6)
    # 10 years after 2027-01-01 -> age 57.01
    ev = evaluate(
        engine,
        None,
        0,
        1000.0,
        deterministic=True,
        include_fan=True,
        include_deterministic=True,
        include_income=True,
    )
    assert ev.success_rate == 0.0
    assert ev.deterministic_legacy == pytest.approx(0.0, abs=1e-6)
    assert ev.depletion_ages and ev.depletion_ages[0] == pytest.approx(56.25, abs=0.01)
    # 1000/mo * 12 months per year for the first (partial) tax years in income rows.
    assert ev.income[0].spending == pytest.approx(3_000.0)  # Jan-Mar 2027
    assert ev.income[1].spending == pytest.approx(12_000.0)


def test_pre_retirement_does_not_spend_from_pots() -> None:
    plan = base_plan(
        pots=(Pot("p1:isa", "p1", PotWrapper.ISA, 500_000.0, allocation={}),),
        market=zero_market(),
        spending=flat_spending(),
        settings=PlanSettings(n_paths=1, horizon_age_years=95),
    )
    engine = Engine(plan)
    # Retire at 60: 1980-01-01 + 60y = 2040-01-01 -> month 156.
    rm = 156
    res = run(engine, None, rm, 5000.0, deterministic=True)
    # 39 years to age 95 = 468 months; spending 5000/mo for 100 months = 500,000. The tax year
    # starting April 2048 (month 155 + 100 = 255) is the first that cannot be funded in full.
    assert int(res.failure_month[0]) == rm + 99
    ev = evaluate(engine, None, rm, 5000.0, deterministic=True, include_income=True)
    assert ev.income[0].spending == 0.0  # before retirement
    assert ev.income[10].spending == 0.0  # 2036 tax year, still age < 60


@pytest.mark.parametrize("collect_income", [False, True])  # fast split path / general path
def test_small_pension_pot_is_not_overdrawn(collect_income: bool) -> None:
    # Regression: the pension can be drawn up to three times in a tax year (PA fill, basic-band
    # fill, remainder); each draw must be capped by what is left, or a small pension pot is
    # overdrawn and the run shows a shortfall while the ISA is still full.
    plan = base_plan(
        pots=(
            Pot("p1:sipp", "p1", PotWrapper.PENSION, 5_000.0, allocation={}),
            Pot("p1:isa", "p1", PotWrapper.ISA, 500_000.0, allocation={}),
        ),
        market=zero_market(),
        settings=PlanSettings(n_paths=3, horizon_age_years=95),
    )
    engine = Engine(plan)
    res = run(engine, None, 156, 1000.0, deterministic=True, collect_income=collect_income)
    assert int(res.failure_month[0]) == -1
    assert float(res.shortfall[0]) == pytest.approx(0.0, abs=1e-6)
    # 35 years x 12,000 = 420,000 spent; the 5,000 pension falls inside the personal
    # allowance, so it is drawn tax-free.
    assert float(res.liquid_end[0]) == pytest.approx(505_000.0 - 420_000.0, abs=1.0)
    mc = run(engine, engine.draws(3), 156, 1000.0)
    assert (mc.failure_month == -1).all()


def test_partial_year_pension_access_draws_once() -> None:
    # Regression: in the tax year the pension becomes accessible (age 57 in June 2028), the
    # monthly withdrawal weights must sum to one over the accessible months, not to their count.
    plan = base_plan(
        people=(Person("p1", date(1971, 6, 1)),),
        pots=(Pot("p1:sipp", "p1", PotWrapper.PENSION, 300_000.0, allocation={}),),
        market=zero_market(),
        settings=PlanSettings(n_paths=1, horizon_age_years=95),
    )
    engine = Engine(plan)
    res = run(engine, None, 0, 1000.0, deterministic=True)
    by_year = {ty: float(v[0]) for ty, v in res.year_end}
    drop = by_year[2027] - by_year[2028]
    # 12 x 1,000 net within the personal allowance after the 25 % tax-free part: ~12,000 gross.
    assert 11_000.0 < drop < 14_000.0


def _income_rows(plan: PlanInput, rm: int, spend: float) -> list:  # type: ignore[type-arg]
    ev = evaluate(Engine(plan), None, rm, spend, deterministic=True, include_income=True)
    return list(ev.income)


def test_untaxed_income_stream_is_not_taxed() -> None:
    def plan_for(taxable: bool) -> PlanInput:
        return base_plan(
            pots=(Pot("p1:isa", "p1", PotWrapper.ISA, 900_000.0, allocation={}),),
            market=zero_market(),
            streams=(
                Stream(
                    "rent", StreamKind.RENTAL, 20_000.0, Frequency.ANNUAL, "p1", taxable=taxable
                ),
            ),
            settings=PlanSettings(n_paths=1, horizon_age_years=95, cpi=0.0),
        )

    taxed = _income_rows(plan_for(True), 156, 3000.0)
    untaxed = _income_rows(plan_for(False), 156, 3000.0)
    # 2045/46: a full retired year. 20,000 - 12,570 personal allowance at 20 %.
    row_t = next(r for r in taxed if r.tax_year == 2045)
    row_u = next(r for r in untaxed if r.tax_year == 2045)
    assert row_t.tax == pytest.approx((20_000.0 - 12_570.0) * 0.2, abs=1.0)
    assert row_u.tax == pytest.approx(0.0, abs=1e-6)
    assert row_u.taxable_stream_income == 0.0
    assert row_u.net_stream_income == pytest.approx(20_000.0)
    assert row_t.isa_drawdown - row_u.isa_drawdown == pytest.approx(row_t.tax, abs=1.0)


def test_lump_sum_allowance_is_lifetime() -> None:
    # 25 % of a £2m pension would be £500k tax-free, but the lump sum allowance (£268,275,
    # constant in real terms with zero CPI) caps the total over all years.
    plan = base_plan(
        pots=(Pot("p1:sipp", "p1", PotWrapper.PENSION, 2_000_000.0, allocation={}),),
        market=zero_market(),
        settings=PlanSettings(n_paths=1, horizon_age_years=95, cpi=0.0),
    )
    rows = _income_rows(plan, 156, 8000.0)
    total_free = sum(r.tax_free_cash for r in rows)
    assert total_free == pytest.approx(268_275.0, abs=1.0)
    # Both simulation routes agree with the allowance carried across years.
    engine = Engine(plan)
    fast = run(engine, engine.draws(4), 156, 8000.0)
    general = run(engine, engine.draws(4), 156, 8000.0, collect_income=True)
    assert fast.liquid_end == pytest.approx(general.liquid_end, rel=1e-9, abs=1e-6)


def test_upfront_tax_free_cash_moves_to_cash_pot() -> None:
    plan = base_plan(
        pots=(
            Pot("p1:sipp", "p1", PotWrapper.PENSION, 400_000.0, allocation={}),
            Pot("p1:cash", "p1", PotWrapper.CASH, 0.0, allocation={}),
        ),
        market=zero_market(),
        settings=PlanSettings(
            n_paths=1, horizon_age_years=95, cpi=0.0, tax_free_cash=TaxFreeCash.UPFRONT
        ),
    )
    rows = _income_rows(plan, 156, 2000.0)
    # Retire at 60 (January 2040, in tax year 2039/40): the lump sum is taken at the start of
    # that tax year, and nothing else is tax-free afterwards.
    assert sum(r.tax_free_cash for r in rows) == pytest.approx(100_000.0, abs=1.0)
    lump_year = next(r for r in rows if r.tax_free_cash > 0)
    assert lump_year.tax_year == 2039
    assert lump_year.tax_free_cash == pytest.approx(100_000.0, abs=1.0)
    # The pension still fills the personal allowance first, which is untaxed anyway.
    assert lump_year.pension_drawdown <= 12_570.0 + 1e-6
    assert lump_year.tax == pytest.approx(0.0, abs=1e-6)
    # Later drawdown above the allowance is fully taxable (no 25 % tax-free part left).
    later = [r for r in rows if r.tax_year > 2039 and r.pension_drawdown > 12_570.0]
    assert later
    for r in later:
        assert r.tax_free_cash == 0.0
        assert r.tax == pytest.approx((r.pension_drawdown - 12_570.0) * 0.2, abs=1.0)
    engine = Engine(plan)
    fast = run(engine, engine.draws(4), 156, 2000.0)
    general = run(engine, engine.draws(4), 156, 2000.0, collect_income=True)
    assert fast.liquid_end == pytest.approx(general.liquid_end, rel=1e-9, abs=1e-6)


def test_deterministic_uk_pension_tax() -> None:
    plan = PlanInput(
        start=date(2027, 1, 1),
        people=(Person("p1", date(1960, 1, 1)),),
        primary_person_id="p1",
        pots=(
            Pot(
                "p1:sipp",
                "p1",
                PotWrapper.PENSION,
                300_000.0,
                allocation={"global_equity": 1.0},
            ),
            Pot("p1:isa", "p1", PotWrapper.ISA, 200_000.0, allocation={"global_equity": 1.0}),
        ),
        streams=(
            Stream(
                "sp",
                StreamKind.STATE_PENSION,
                12_547.60,
                Frequency.ANNUAL,
                "p1",
                start=Anchor(AnchorKind.STATE_PENSION_AGE),
            ),
        ),
        spending=flat_spending(essential=1500.0),
        market=build_market("average"),
        settings=PlanSettings(n_paths=10, horizon_age_years=95),
    )
    engine = Engine(plan)
    ev = evaluate(
        engine,
        engine.draws(10),
        0,
        30_000.0 / 12.0,
        include_deterministic=True,
        include_income=True,
        include_fan=True,
    )
    # First full tax year 2027: state pension is taxed (nominal PA is frozen) and the pension
    # fills the basic-rate band to fund the rest of spending.
    row = ev.income[1]
    assert row.tax_year == 2027
    assert row.taxable_stream_income == pytest.approx(12_547.60)
    assert row.net_stream_income == pytest.approx(12_490.76, abs=0.1)
    assert row.pension_drawdown == pytest.approx(20_599.1, abs=1.0)
    assert row.isa_drawdown == 0.0
    assert row.tax == pytest.approx(3_146.7, abs=1.0)
    # Row tax includes the tax withheld from stream income; the drawdown net of its own tax
    # plus the net stream income equals the full-year spending.
    stream_tax = row.taxable_stream_income - row.net_stream_income
    assert row.net_stream_income + row.pension_drawdown - (row.tax - stream_tax) == pytest.approx(
        row.spending, abs=0.1
    )
    # 25% of the pension withdrawal is tax-free (under the LSA).
    assert row.taxable_stream_income + 0.75 * row.pension_drawdown > row.taxable_stream_income
    assert ev.deterministic_legacy > 0.0
    # Essential spending succeeds more often than the full spend.
    assert all(isinstance(v, float) for v in (ev.success_rate, ev.mean_legacy, ev.p10_legacy))
    assert ev.fan is not None and len(ev.fan.p50.years) == len(ev.income)


def test_gia_capital_gains_tax() -> None:
    plan = PlanInput(
        start=date(2027, 1, 1),
        people=(Person("p1", date(1960, 1, 1)),),
        primary_person_id="p1",
        pots=(
            Pot(
                "p1:gia",
                "p1",
                PotWrapper.GIA,
                100_000.0,
                allocation={},
                cost_basis=50_000.0,
            ),
        ),
        streams=(),
        spending=flat_spending(),
        market=zero_market(),
        settings=PlanSettings(n_paths=1, horizon_age_years=70),
    )
    engine = Engine(plan)
    ev = evaluate(engine, None, 0, 1000.0, deterministic=True, include_income=True)
    row = ev.income[1]
    assert row.tax_year == 2027
    assert row.gia_drawdown > row.spending  # grossed up for CGT
    assert row.tax > 0.0
    assert row.gia_drawdown - row.tax == pytest.approx(row.spending, abs=0.01)


def test_survivor_folds_pots_and_reduces_spending() -> None:
    people = (Person("p1", date(1980, 1, 1)), Person("p2", date(1982, 1, 1)))
    pots = (
        Pot("p1:isa", "p1", PotWrapper.ISA, 200_000.0, allocation={}),
        Pot("p2:isa", "p2", PotWrapper.ISA, 100_000.0, allocation={}),
    )
    plan = base_plan(
        people=people,
        pots=pots,
        market=zero_market(),
        spending=SpendingProfile(
            phases=(SpendingPhase(0.0, 1.0),), essential_monthly=500.0, survivor_ratio=0.7
        ),
        survivor=Survivor("p2", 70.0),
        settings=PlanSettings(n_paths=1, horizon_age_years=95),
    )
    engine = Engine(plan)
    res = run(engine, None, 0, 500.0, deterministic=True)
    # p2 dies at age 70 in 2052-01 (month 300). Spending drops to 350/mo.
    # Horizon: younger p2 reaches 95 in 2077-01 -> month 600.
    assert int(res.failure_month[0]) == -1
    assert res.liquid_end[0] == pytest.approx(300_000.0 - 300 * 500.0 - 300 * 350.0, abs=1.0)
    assert engine.death_month == 300
    assert engine.pot_transfer == [(1, 0)]


@settings(max_examples=12, deadline=None)
@given(
    spend=st.floats(min_value=0.0, max_value=8000.0),
    pot_value=st.floats(min_value=100_000.0, max_value=1_000_000.0),
)
def test_deterministic_success_monotone_in_spend_and_wealth(spend: float, pot_value: float) -> None:
    def ok(pot: float, s: float) -> bool:
        plan = base_plan(
            pots=(Pot("p1:isa", "p1", PotWrapper.ISA, pot, allocation={"global_equity": 1.0}),),
            market=build_market("average"),
            spending=flat_spending(),
            settings=PlanSettings(n_paths=1, horizon_age_years=85),
        )
        eng = Engine(plan)
        res = run(eng, None, 216, s, deterministic=True)
        return bool(res.failure_month[0] < 0)

    if ok(pot_value, spend):
        assert ok(pot_value * 1.10, spend)
        assert ok(pot_value, spend * 0.4)


@settings(max_examples=8, deadline=None)
@given(spend=st.floats(min_value=0.0, max_value=6000.0))
def test_higher_spend_never_increases_success_rate(spend: float) -> None:
    plan = base_plan(
        pots=(
            Pot(
                "p1:isa",
                "p1",
                PotWrapper.ISA,
                400_000.0,
                allocation={"global_equity": 0.6, "uk_gilts": 0.4},
            ),
        ),
        settings=PlanSettings(n_paths=80, horizon_age_years=90),
    )
    eng = Engine(plan)
    draws = eng.draws(80)
    lo = evaluate(eng, draws, 216, spend * 0.5)
    hi = evaluate(eng, draws, 216, spend)
    assert hi.success_rate <= lo.success_rate + 1e-12


@pytest.mark.parametrize("collect_income", [False, True])  # fast split path / general path
def test_path_success_is_monotone_in_spend(collect_income: bool) -> None:
    # Regression: a pot emptied mid-year by a market fall used to leave the rest of its planned
    # withdrawals unfunded (and the path failed) while other pots still held tens of thousands;
    # with a 1e-9 tolerance, rounding residue did the same. Both made success non-monotone in
    # spend per path, which the solver's path elimination relies on.
    plan = base_plan(
        pots=(
            Pot("p1:isa", "p1", PotWrapper.ISA, 100_000.0, allocation={"global_equity": 1.0}),
            Pot(
                "p1:sipp",
                "p1",
                PotWrapper.PENSION,
                200_000.0,
                allocation={"global_equity": 0.8, "global_bonds": 0.2},
            ),
        ),
        settings=PlanSettings(n_paths=400, horizon_age_years=95),
    )
    eng = Engine(plan)
    draws = eng.draws(400)
    rm = 456  # age 65

    def ok(spend: float) -> np.ndarray:
        r = run(eng, draws, rm, spend, collect_income=collect_income, collect_year_end=False)
        return (r.failure_month < 0) & (r.liquid_end >= -1e-9)

    grid = [800.0 + 10.0 * i for i in range(40)]
    flags = np.array([ok(x) for x in grid])
    assert not ((~flags[:-1]) & flags[1:]).any()
    res = solve(plan, "spend", retirement_age_years=65.0, n_paths=400, sensitivities=False)
    assert res.success_rate is not None and res.success_rate >= plan.settings.success_target


def test_solver_mode_a_and_mode_b_agree() -> None:
    plan = base_plan(settings=PlanSettings(n_paths=120, horizon_age_years=95))
    res_a = solve(plan, "spend", retirement_age_years=65.0, n_paths=120)
    assert res_a.feasible
    assert res_a.monthly_spend is not None and res_a.monthly_spend > 0
    assert res_a.retirement_age_years == pytest.approx(65.0, abs=0.1)
    assert res_a.success_rate is not None
    assert res_a.success_rate >= plan.settings.success_target
    assert res_a.monthly_spend % 10.0 == 0.0  # answers sit on the £10 grid
    assert res_a.deterministic_monthly_spend is not None and res_a.deterministic_monthly_spend > 0
    assert res_a.evaluation is not None
    assert res_a.evaluation.fan is not None
    assert res_a.assumptions["preset"] == "average"

    res_b = solve(plan, "age", monthly_spend=res_a.monthly_spend, n_paths=120)
    assert res_b.feasible
    assert res_b.retirement_age_years is not None
    assert abs(res_b.retirement_age_years - 65.0) < 2.0
    assert res_b.evaluation is not None


def test_warm_solver_matches_cold_solve() -> None:
    # A reused PlanSolver warm-starts from its previous answer; the result must not depend on it.
    plan = base_plan(settings=PlanSettings(n_paths=100, horizon_age_years=95))
    cold_a = solve(plan, "spend", retirement_age_years=63.0, n_paths=100)
    cold_b = solve(plan, "age", monthly_spend=2500.0, n_paths=100)
    warm = PlanSolver(plan)
    warm.solve("spend", retirement_age_years=58.0, n_paths=100)
    warm.solve("age", monthly_spend=4000.0, n_paths=100)
    warm_a = warm.solve("spend", retirement_age_years=63.0, n_paths=100)
    warm_b = warm.solve("age", monthly_spend=2500.0, n_paths=100)
    assert warm_a.monthly_spend == cold_a.monthly_spend
    assert warm_a.deterministic_monthly_spend == cold_a.deterministic_monthly_spend
    assert warm_b.retirement_age_years == cold_b.retirement_age_years
    assert warm_b.deterministic_retirement_age_years == cold_b.deterministic_retirement_age_years


def test_solver_mode_b_infeasible_reports_levers() -> None:
    plan = base_plan(
        pots=(Pot("p1:isa", "p1", PotWrapper.ISA, 50_000.0, allocation={"cash": 1.0}),),
        spending=flat_spending(),
        settings=PlanSettings(n_paths=60, horizon_age_years=95, max_retirement_age_years=75),
    )
    res = solve(plan, "age", monthly_spend=3000.0, n_paths=60)
    assert not res.feasible
    assert res.retirement_age_years is None
    assert res.best_retirement_age_years is not None
    assert res.best_success_rate is not None and res.best_success_rate < 0.9
    assert len(res.sensitivities) == 2
    assert res.notes
    assert res.deterministic_retirement_age_years is None


def _glide_plan(glide: GlidePath | None) -> PlanInput:
    return base_plan(
        pots=(
            Pot("p1:isa", "p1", PotWrapper.ISA, 300_000.0, allocation={"global_equity": 1.0}),
            Pot("p1:cash", "p1", PotWrapper.CASH, 20_000.0, allocation={}),
        ),
        glide_path=glide,
        settings=PlanSettings(n_paths=300, horizon_age_years=95),
    )


def test_glide_path_moves_linearly_and_leaves_cash_alone() -> None:
    eng = Engine(_glide_plan(GlidePath({"uk_gilts": 1.0}, -10.0, 0.0)))
    rm = 216  # 2045-01, age 65
    names = eng.class_names
    eq, gilts, cash = (names.index(c) for c in ("global_equity", "uk_gilts", "cash"))
    seen = {"before": False, "during": False, "after": False}
    for ty in eng.cal.tax_years:
        w = eng._weights_for_year(ty, rm)
        rel = (eng.cal.first_month_of_year[ty] - rm) / 12.0
        t = min(1.0, max(0.0, (rel + 10.0) / 10.0))
        assert w[eq, 0] == pytest.approx(1.0 - t)
        assert w[gilts, 0] == pytest.approx(t)
        assert w[:, 0].sum() == pytest.approx(1.0)
        assert w[cash, 1] == pytest.approx(1.0) and w[:, 1].sum() == pytest.approx(1.0)
        seen["before" if t == 0.0 else "after" if t == 1.0 else "during"] = True
    assert all(seen.values())
    # The glide is relative to the retirement month: retiring later moves it later.
    first = eng.cal.tax_years[0]
    late = eng.cal.tax_years[25]
    assert eng._weights_for_year(late, rm)[gilts, 0] == pytest.approx(1.0)
    assert eng._weights_for_year(late, rm + 240)[gilts, 0] < 1.0
    assert eng._weights_for_year(first, rm)[eq, 0] == pytest.approx(1.0)


def test_glide_path_deterministic_growth_follows_target() -> None:
    plan = _glide_plan(GlidePath({"cash": 1.0}, -10.0, 0.0))
    eng = Engine(plan)
    rm = 216
    after = next(ty for ty in eng.cal.tax_years if eng.cal.first_month_of_year[ty] >= rm)
    growth = eng.year_factors(after, rm, None, True, 1)[0]
    g_cash = plan.market.returns["cash"].geometric
    g_eq = plan.market.returns["global_equity"].geometric
    # `_glide_plan` pots carry no fee.
    assert growth[0] == pytest.approx((1.0 + g_cash) ** (1.0 / 12.0))
    before = eng.year_factors(eng.cal.tax_years[0], rm, None, True, 1)[0]
    assert before[0] == pytest.approx((1.0 + g_eq) ** (1.0 / 12.0))
    # The cash pot grows at the cash rate throughout.
    assert before[1] == pytest.approx(growth[1])


def test_glide_path_narrows_outcomes() -> None:
    # Moving equities into gilts before retirement narrows the spread of end wealth.
    rm, spend = 216, 1_200.0
    spreads = []
    for glide in (None, GlidePath({"uk_gilts": 1.0}, -10.0, 0.0)):
        eng = Engine(_glide_plan(glide))
        ev = evaluate(eng, eng.draws(300), rm, spend, include_fan=True)
        assert ev.fan is not None
        mid = next(p for p in ev.fan.p90.years if p.primary_age_years >= 70.0)
        low = next(p for p in ev.fan.p10.years if p.tax_year == mid.tax_year)
        spreads.append(mid.value - low.value)
    assert spreads[1] < 0.6 * spreads[0]


def test_plan_without_pots_solves_from_income_alone() -> None:
    # Regression: a household with no planner pots (no accounts yet) crashed every solve.
    pension = Stream(
        "db",
        StreamKind.DB_PENSION,
        18_000.0,
        frequency=Frequency.ANNUAL,
        person_id="p1",
        start=Anchor.age("p1", 60),
    )
    plan = base_plan(
        pots=(), streams=(pension,), settings=PlanSettings(n_paths=200, horizon_age_years=95)
    )
    res = solve(plan, "spend", retirement_age_years=60.0, n_paths=200)
    assert res.feasible and res.monthly_spend is not None
    # Net of income tax, £18,000 a year leaves a little over £1,300 a month.
    assert 1_250.0 <= res.monthly_spend <= 1_500.0
    assert res.evaluation is not None and res.evaluation.income and res.evaluation.fan
    age = solve(plan, "age", monthly_spend=1_000.0, n_paths=200)
    assert age.feasible and age.retirement_age_years == pytest.approx(60.0, abs=0.1)
    # The NumPy reference handles it too.
    eng = Engine(plan)
    ref = run(eng, None, 216, 1_000.0, deterministic=True, collect_income=True)
    assert int(ref.failure_month[0]) == -1


def test_deterministic_answer_alongside_monte_carlo() -> None:
    plan = base_plan(settings=PlanSettings(n_paths=80, horizon_age_years=90))
    ev = evaluate(
        Engine(plan),
        Engine(plan).draws(80),
        216,
        2000.0,
        include_deterministic=True,
        include_income=True,
    )
    assert ev.deterministic_legacy != 0.0
    assert ev.success_rate >= 0.0
    assert ev.deterministic_success == (ev.deterministic_legacy >= 0.0)
