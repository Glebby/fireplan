"""The compiled kernel must reproduce the NumPy reference implementation (`_run_general`)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pytest
from fireplan_engine import simulate
from fireplan_engine.model import (
    Anchor,
    CareBump,
    Frequency,
    GlidePath,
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
from fireplan_engine.simulate import Engine, run
from fireplan_engine.solver import solve

EQ = {"global_equity": 0.7, "uk_gilts": 0.3}


def rich_plan(**overrides: object) -> PlanInput:
    """Two people, every wrapper, salary, contributions, DB + State Pension, one-offs."""
    p1, p2 = Person("p1", date(1975, 6, 1)), Person("p2", date(1978, 2, 1))
    values: dict[str, object] = dict(
        start=date(2027, 1, 1),
        people=(p1, p2),
        primary_person_id="p1",
        pots=(
            Pot("p1:sipp", "p1", PotWrapper.PENSION, 350_000.0, EQ, fee_rate=0.004),
            Pot("p2:isa", "p2", PotWrapper.ISA, 40_000.0, EQ, fee_rate=0.004),
            Pot("p1:isa", "p1", PotWrapper.ISA, 120_000.0, EQ, fee_rate=0.004),
            Pot("p1:gia", "p1", PotWrapper.GIA, 90_000.0, EQ, cost_basis=50_000.0, fee_rate=0.004),
            Pot("p2:sipp", "p2", PotWrapper.PENSION, 150_000.0, EQ, fee_rate=0.004),
            Pot("p2:lisa", "p2", PotWrapper.LISA, 30_000.0, EQ, fee_rate=0.004),
            Pot("p2:cash", "p2", PotWrapper.CASH, 25_000.0, {}),
        ),
        streams=(
            Stream(
                "sal",
                StreamKind.EMPLOYMENT,
                5_000.0,
                person_id="p1",
                end=Anchor.retirement("p1"),
            ),
            Stream(
                "con",
                StreamKind.CONTRIBUTION,
                800.0,
                person_id="p1",
                end=Anchor.retirement("p1"),
                target_pot_id="p1:sipp",
            ),
            Stream(
                "db",
                StreamKind.DB_PENSION,
                6_000.0,
                frequency=Frequency.ANNUAL,
                person_id="p2",
                start=Anchor.age("p2", 62),
                survivor_fraction=0.5,
            ),
            Stream(
                "sp",
                StreamKind.STATE_PENSION,
                11_900.0,
                frequency=Frequency.ANNUAL,
                person_id="p1",
                start=Anchor.age("p1", 67),
            ),
            Stream(
                "car",
                StreamKind.ONE_OFF,
                -25_000.0,
                start=Anchor.age("p1", 64),
            ),
            Stream(
                "inherit",
                StreamKind.ONE_OFF,
                60_000.0,
                start=Anchor.age("p1", 70),
                target_pot_id="p1:isa",
            ),
        ),
        spending=SpendingProfile(
            phases=(SpendingPhase(0.0, 1.0), SpendingPhase(75.0, 0.8), SpendingPhase(85.0, 0.7)),
            care=CareBump(88.0, 3.0, 0.5),
            essential_monthly=1_500.0,
        ),
        market=build_market("average"),
        settings=PlanSettings(n_paths=300, horizon_age_years=95),
    )
    values.update(overrides)
    return PlanInput(**values)  # type: ignore[arg-type]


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
