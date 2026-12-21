"""The compiled kernel must reproduce the NumPy reference implementation (`_run_general`)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from fireplan_engine import simulate
from fireplan_engine.model import GlidePath, PlanSettings, Survivor, TaxFreeCash
from fireplan_engine.simulate import Engine, run
from fireplan_engine.solver import solve
from plans import rich_plan

VARIANTS: dict[str, dict[str, object]] = {
    "base": {},
    "survivor": {"survivor": Survivor("p1", 78.0)},
    "upfront": {"settings": PlanSettings(n_paths=300, tax_free_cash=TaxFreeCash.UPFRONT)},
    "floor": {"settings": PlanSettings(n_paths=300, legacy_floor=100_000.0)},
    "glide": {"glide_path": GlidePath({"global_equity": 0.4, "uk_gilts": 0.6})},
}


def _reference(engine: Engine, *args: object, **kwargs: object) -> simulate.RunResult:
    return simulate._run_general(engine, *args, **kwargs)  # type: ignore[arg-type]


def _compare(a: simulate.RunResult, b: simulate.RunResult) -> None:
    np.testing.assert_allclose(a.liquid_end, b.liquid_end, rtol=1e-7, atol=0.05)
    np.testing.assert_allclose(a.shortfall, b.shortfall, rtol=1e-6, atol=0.05)
    # Paths sitting exactly on a tolerance can flip; allow one in 300.
    assert np.mean(a.failure_month != b.failure_month) <= 1 / 300 + 1e-12
    assert len(a.year_end) == len(b.year_end)
    for (ty_a, va), (ty_b, vb) in zip(a.year_end, b.year_end, strict=True):
        assert ty_a == ty_b
        np.testing.assert_allclose(va, vb, rtol=1e-7, atol=0.05)


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize(("age", "spend"), [(58, 2_500.0), (63, 4_000.0), (67, 7_000.0)])
def test_kernel_matches_reference_monte_carlo(variant: str, age: int, spend: float) -> None:
    plan = rich_plan(**VARIANTS[variant])
    engine = Engine(plan)
    draws = engine.draws(300)
    rm = engine.cal.month_of(date(1975 + age, 6, 1))
    kern = run(engine, draws, rm, spend, collect_year_end=True)
    ref = _reference(engine, draws, rm, spend, collect_year_end=True)
    _compare(kern, ref)


@pytest.mark.parametrize("variant", sorted(VARIANTS))
@pytest.mark.parametrize("essentials_only", [False, True])
def test_kernel_matches_reference_deterministic(variant: str, essentials_only: bool) -> None:
    plan = rich_plan(**VARIANTS[variant])
    engine = Engine(plan)
    rm = engine.cal.month_of(date(2035, 6, 1))
    for spend in (1_000.0, 3_500.0, 6_000.0, 12_000.0):
        kern = run(engine, None, rm, spend, deterministic=True, essentials_only=essentials_only)
        ref = _reference(
            engine, None, rm, spend, deterministic=True, essentials_only=essentials_only
        )
        _compare(kern, ref)


def test_kernel_path_subset_matches_full_run() -> None:
    engine = Engine(rich_plan())
    draws = engine.draws(300)
    rm = engine.cal.month_of(date(2038, 6, 1))
    full = run(engine, draws, rm, 4_500.0, collect_year_end=False)
    idx = np.arange(0, 300, 7, dtype=np.int64)
    sub = run(engine, draws, rm, 4_500.0, collect_year_end=False, path_indices=idx)
    np.testing.assert_array_equal(sub.liquid_end, full.liquid_end[idx])
    np.testing.assert_array_equal(sub.failure_month, full.failure_month[idx])


def test_solver_answers_match_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = rich_plan(settings=PlanSettings(n_paths=400, horizon_age_years=95))
    fast_a = solve(plan, "spend", retirement_age_years=60.0, n_paths=400, sensitivities=False)
    fast_b = solve(plan, "age", monthly_spend=3_000.0, n_paths=400, sensitivities=False)
    monkeypatch.setattr(simulate, "USE_KERNEL", False)
    ref_a = solve(plan, "spend", retirement_age_years=60.0, n_paths=400, sensitivities=False)
    ref_b = solve(plan, "age", monthly_spend=3_000.0, n_paths=400, sensitivities=False)
    assert fast_a.feasible == ref_a.feasible
    assert fast_a.monthly_spend == pytest.approx(ref_a.monthly_spend, abs=10.0)
    assert fast_a.success_rate == pytest.approx(ref_a.success_rate, abs=1 / 400)
    assert fast_b.feasible == ref_b.feasible
    assert fast_b.retirement_age_years == ref_b.retirement_age_years
    assert fast_a.deterministic_monthly_spend == pytest.approx(
        ref_a.deterministic_monthly_spend, abs=10.0
    )
