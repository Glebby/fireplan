"""Solvers: Mode A (age -> spend) and Mode B (spend -> age), with infeasibility levers.

Bisection over a monotone success probability, using common random numbers (one fixed set of
draws for every evaluation in a solve). See ADR 0007 / decision 30.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

import numpy as np

from fireplan_engine.calendar import add_months
from fireplan_engine.jurisdiction.base import Jurisdiction
from fireplan_engine.model import PlanInput
from fireplan_engine.results import Evaluation, Sensitivity, SolveResult
from fireplan_engine.simulate import Engine, evaluate, run

SPEND_RESOLUTION = 10.0  # £ per month
MAX_SPEND = 1_000_000.0


class _Search:
    """Bisection over a monotone success predicate, simulating only undecided paths.

    A probe at `x` classifies every active path as success/failure at that point. Paths whose
    outcome can no longer change anywhere in the remaining bracket are dropped: failures when
    the bracket moves to harder values, successes when it moves to easier ones. This keeps the
    simulated path count falling as the bracket narrows (common random numbers throughout).
    """

    def __init__(self, solver: _Solver, n_paths: int) -> None:
        self.solver = solver
        self.n_paths = n_paths
        self.active = np.arange(n_paths, dtype=np.int64)
        self.known_success = 0

    def probe(self, rm: int, spend: float, *, essentials_only: bool = False) -> tuple[float, bool]:
        solver = self.solver
        if self.active.size:
            ok = solver._active_success(rm, spend, self.active, essentials_only)
            n_ok = int(ok.sum())
            total = self.known_success + n_ok
            rate = total / self.n_paths
            feasible = rate >= solver.target
            if feasible:
                # The bracket moves to higher spend / earlier retirement: failures stay failed.
                self.active = self.active[ok]
            else:
                # The bracket moves to lower spend / later retirement: successes stay successes.
                self.known_success = total
                self.active = self.active[~ok]
        else:
            rate = self.known_success / self.n_paths
            feasible = rate >= solver.target
        solver._memo[(rm, round(max(0.0, spend), 4))] = rate
        return rate, feasible


class _Solver:
    def __init__(
        self,
        plan: PlanInput,
        jurisdiction: Jurisdiction | None,
        n_paths: int,
        engine: Engine | None = None,
    ) -> None:
        self.plan = plan
        self.engine = engine if engine is not None else Engine(plan, jurisdiction)
        self.cal = self.engine.cal
        self.n_paths = n_paths
        self.draws = self.engine.draws(n_paths)
        self.target = plan.settings.success_target
        self._memo: dict[tuple[int, float], float] = {}
        self._det_memo: dict[tuple[int, float], tuple[bool, float]] = {}
        # Warm-start hints from the previous solve on this solver (slider drags). Answers are
        # grid-unique, so hints change only the work done, never the result.
        self.last_spend: float | None = None
        self.last_month: int | None = None

    # -- months ------------------------------------------------------------------------------

    def month_for_age(self, age_years: float) -> int:
        primary = self.plan.people[self.engine.primary_idx]
        d = add_months(primary.birth_date, round(age_years * 12))
        return self.cal.month_of(d)

    def age_for_month(self, month: int) -> float:
        return self.cal.age(self.plan.primary_person_id, month)

    # -- success probability ------------------------------------------------------------------

    def _active_success(
        self,
        rm: int,
        spend: float,
        active: np.ndarray,
        essentials_only: bool = False,
    ) -> np.ndarray:
        floor = self.plan.settings.legacy_floor
        res = run(
            self.engine,
            self.draws,
            rm,
            max(0.0, spend),
            essentials_only=essentials_only,
            collect_year_end=False,
            path_indices=active,
        )
        if floor <= 0.0:
            return (res.failure_month < 0) & (res.liquid_end >= -1e-9)
        return (res.failure_month < 0) & (res.liquid_end >= floor - 1e-9)

    def success(self, rm: int, spend: float) -> float:
        key = (rm, round(max(0.0, spend), 4))
        val = self._memo.get(key)
        if val is None:
            res = run(self.engine, self.draws, rm, max(0.0, spend), collect_year_end=False)
            floor = self.plan.settings.legacy_floor
            ok = (res.failure_month < 0) & (res.liquid_end >= floor - 1e-9)
            val = float(np.mean(ok))
            self._memo[key] = val
        return val

    def det_ok(self, rm: int, spend: float) -> bool:
        return self.det_probe(rm, spend)[0]

    def det_probe(self, rm: int, spend: float) -> tuple[bool, float]:
        """Deterministic success and a continuous margin (end wealth above floor - shortfall).

        The margin only steers the search (it is monotone in spend and retirement month);
        bracket decisions always use the exact success flag.
        """
        key = (rm, round(max(0.0, spend), 4))
        val = self._det_memo.get(key)
        if val is None:
            res = run(
                self.engine,
                None,
                rm,
                max(0.0, spend),
                deterministic=True,
                collect_year_end=False,
            )
            floor = self.plan.settings.legacy_floor
            ok = bool(res.failure_month[0] < 0 and res.liquid_end[0] >= floor - 1e-9)
            margin = float(res.liquid_end[0]) - floor - float(res.shortfall[0])
            val = (ok, margin)
            self._det_memo[key] = val
        return val

    def _interp_search(
        self,
        good: float,
        bad: float,
        m_good: float,
        m_bad: float,
        probe: Callable[[float], tuple[bool, float]],
        resolution: float,
        integer: bool,
    ) -> float:
        """Shrink [good, bad] to within `resolution`, returning the last good point.

        Illinois-style false position on the margin, safeguarded to stay strictly inside the
        bracket, plus a closing probe one step across whenever the estimate says the root is
        within one resolution step (so typical solves take ~5 runs instead of ~12).
        """
        side = 0
        bisect_next = False
        for _ in range(60):
            width = abs(bad - good)
            if width <= resolution:
                break
            direction = 1.0 if bad > good else -1.0
            if not bisect_next and m_good > 0.0 and m_bad < 0.0:
                x = good + (bad - good) * m_good / (m_good - m_bad)
            else:
                x = 0.5 * (good + bad)
            bisect_next = False
            step = 1.0 if integer else 0.5 * resolution
            lo_, hi_ = min(good, bad) + step, max(good, bad) - step
            x = min(max(x, lo_), hi_) if lo_ <= hi_ else 0.5 * (good + bad)
            if integer:
                x = float(round(x))
            ok, m = probe(x)
            # Near depletion the margin and the success flag can disagree (a small shortfall
            # with money left in another pot); interpolation is then meaningless, so bisect.
            if ok != (m >= 0.0):
                bisect_next = True
            if ok:
                good, m_good = x, max(m, 0.0)
                if side == 1:
                    m_bad *= 0.5
                side = 1
            else:
                bad, m_bad = x, min(m, -1e-9)
                if side == -1:
                    m_good *= 0.5
                side = -1
            if bisect_next:
                continue
            # Closing probe: one resolution step from `good` towards `bad`.
            if abs(bad - good) > resolution and m_good > 0.0 and m_bad < 0.0:
                est = good + (bad - good) * m_good / (m_good - m_bad)
                if abs(est - good) < resolution:
                    y = good + direction * (1.0 if integer else 0.9 * resolution)
                    ok_y, m_y = probe(y)
                    if ok_y:
                        good, m_good = y, max(m_y, 0.0)
                    else:
                        bad, m_bad = y, min(m_y, -1e-9)
        return good

    # -- Mode A: age -> spend ----------------------------------------------------------------

    @staticmethod
    def _last_true(
        probe: Callable[[int], tuple[float, bool]],
        lo: int,
        hi: int,
        hint: int | None,
        step: int,
    ) -> tuple[int | None, float]:
        """Largest integer x in [lo, hi] with probe(x) feasible (feasible, then infeasible).

        Returns (None, rate at lo) when even `lo` is infeasible. Starts from `hint` when given
        (expanding geometrically from it), otherwise from `lo`. The answer is unique on the
        integer grid, so it does not depend on the hint or the probe order.
        """
        step = max(1, step)
        good: tuple[int, float] | None = None
        bad: tuple[int, float] | None = None
        if hint is not None:
            h = min(hi, max(lo, hint))
            rate, ok = probe(h)
            if ok:
                good = (h, rate)
            else:
                bad = (h, rate)
                s = step
                while True:
                    x = max(lo, h - s)
                    rate, ok = probe(x)
                    if ok:
                        good = (x, rate)
                        break
                    bad = (x, rate)
                    if x == lo:
                        return None, rate
                    h, s = x, s * 2
        else:
            rate, ok = probe(lo)
            if not ok:
                return None, rate
            good = (lo, rate)
        assert good is not None
        if bad is None:
            s = step
            while True:
                if good[0] >= hi:
                    return good
                x = min(hi, good[0] + s)
                rate, ok = probe(x)
                if ok:
                    good = (x, rate)
                    s *= 2
                else:
                    bad = (x, rate)
                    break
        while bad[0] - good[0] > 1:
            mid = (good[0] + bad[0]) // 2
            rate, ok = probe(mid)
            if ok:
                good = (mid, rate)
            else:
                bad = (mid, rate)
        return good

    def max_spend_mc(self, rm: int, hint: float | None = None) -> tuple[float, float]:
        """(answer, best achievable success) — answer is 0 with success<target if infeasible.

        The answer is the largest multiple of SPEND_RESOLUTION meeting the target.
        """
        search = _Search(self, self.n_paths)
        res = SPEND_RESOLUTION
        k_max = int(MAX_SPEND / res)
        k_hint = None
        step = int(1000.0 / res)
        if hint is not None and hint > 0.0:
            k_hint = round(hint / res)
            step = max(1, round(0.03 * k_hint))
        k, rate = self._last_true(lambda k: search.probe(rm, k * res), 0, k_max, k_hint, step)
        if k is None:
            return 0.0, rate
        return k * res, rate

    def max_spend_det(self, rm: int) -> float:
        """Largest multiple of SPEND_RESOLUTION the deterministic projection sustains."""
        res = SPEND_RESOLUTION
        k_max = int(MAX_SPEND / res)

        def probe(k: float) -> tuple[bool, float]:
            return self.det_probe(rm, round(k) * res)

        ok0, m_lo = probe(0)
        if not ok0:
            return 0.0
        lo = 0.0
        hi = 1000.0 / res
        ok_hi, m_hi = probe(hi)
        while ok_hi and hi < k_max:
            # Extrapolate the margin linearly to jump straight past the root.
            slope = (m_lo - m_hi) / (hi - lo) if hi > lo else 0.0
            guess = hi + m_hi / slope * 1.1 if slope > 0.0 else hi * 2.0
            lo, m_lo = hi, m_hi
            hi = float(min(k_max, round(max(hi * 1.25, min(guess, hi * 4.0)))))
            ok_hi, m_hi = probe(hi)
        if ok_hi:
            return MAX_SPEND
        k = self._interp_search(lo, hi, m_lo, m_hi, probe, 1.0, integer=True)
        return round(k) * res

    # -- Mode B: spend -> age ----------------------------------------------------------------

    def age_bounds_months(self) -> tuple[int, int]:
        primary = self.plan.people[self.engine.primary_idx]
        max_age = self.plan.settings.max_retirement_age_years
        hi = self.month_for_age(max_age)
        # If retiring at max age is past the horizon, clamp to horizon.
        hi = max(0, min(self.cal.n_months - 1, hi))
        lo = self.cal.month_of(primary.birth_date)  # month 0 if already past birth
        return max(0, min(lo, hi)), hi

    def min_age_mc(self, spend: float, hint: int | None = None) -> tuple[int | None, float]:
        """Earliest retirement month meeting the target, and its success (or max-age success)."""
        search = _Search(self, self.n_paths)
        lo, hi = self.age_bounds_months()
        # x = months before the latest allowed retirement: feasible for small x.
        x, rate = self._last_true(
            lambda x: search.probe(hi - x, spend),
            0,
            hi - lo,
            None if hint is None else hi - hint,
            6 if hint is not None else 12,
        )
        if x is None:
            return None, rate
        return hi - x, rate

    def min_age_det(self, spend: float) -> int | None:
        lo, hi = self.age_bounds_months()
        ok_lo, m_lo = self.det_probe(lo, spend)
        if ok_lo:
            return lo
        ok_hi, m_hi = self.det_probe(hi, spend)
        if not ok_hi:
            return None
        found = self._interp_search(
            float(hi),
            float(lo),
            m_hi,
            m_lo,
            lambda x: self.det_probe(int(x), spend),
            1.0,
            integer=True,
        )
        return int(found)

    # -- full evaluation ---------------------------------------------------------------------

    def full_evaluation(self, rm: int, spend: float, essentials: bool = True) -> Evaluation:
        ev = evaluate(
            self.engine,
            self.draws,
            rm,
            spend,
            include_fan=True,
            include_deterministic=True,
            include_income=True,
        )
        # With no essential spending set the rate would trivially be 100 %: skip the extra run
        # and leave it unset (NaN).
        if essentials and self.plan.spending.essential_monthly > 0.0:
            er = run(
                self.engine,
                self.draws,
                rm,
                spend,
                essentials_only=True,
                collect_year_end=False,
            )
            floor = self.plan.settings.legacy_floor
            ess = float(np.mean((er.failure_month < 0) & (er.liquid_end >= floor - 1e-9)))
            ev = replace(ev, essentials_success_rate=ess)
        return ev

    def assumptions(self, mode: str) -> dict[str, object]:
        p = self.plan
        return {
            "mode": mode,
            "preset": p.market.name,
            "cpi": p.settings.cpi,
            "success_target": p.settings.success_target,
            "legacy_floor": p.settings.legacy_floor,
            "horizon_age_years": p.settings.horizon_age_years,
            "n_paths": self.n_paths,
            "seed": p.settings.seed,
            "start": p.start.isoformat(),
            "survivor": p.survivor is not None,
            "glide_path": p.glide_path is not None,
        }


class PlanSolver:
    """Reusable solver for one plan: keeps the engine, draws and memo tables warm.

    Callers that solve the same plan repeatedly (a slider being dragged) should keep one
    `PlanSolver` and call `solve` on it; results are identical to the `solve` function.
    Not thread-safe: use one instance per thread at a time.
    """

    def __init__(self, plan: PlanInput, jurisdiction: Jurisdiction | None = None) -> None:
        self.plan = plan
        self.jurisdiction = jurisdiction
        self.engine = Engine(plan, jurisdiction)
        self._solvers: dict[int, _Solver] = {}

    def _solver(self, n_paths: int) -> _Solver:
        s = self._solvers.get(n_paths)
        if s is None:
            s = _Solver(self.plan, self.jurisdiction, n_paths, engine=self.engine)
            self._solvers[n_paths] = s
        return s

    def solve(
        self,
        mode: str = "spend",
        *,
        retirement_age_years: float | None = None,
        monthly_spend: float | None = None,
        n_paths: int | None = None,
        sensitivities: bool = True,
    ) -> SolveResult:
        if mode not in ("spend", "age"):
            raise ValueError(f"unknown solve mode {mode!r}")
        n = n_paths if n_paths is not None else self.plan.settings.n_paths
        return _solve(
            self._solver(n),
            mode,
            retirement_age_years=retirement_age_years,
            monthly_spend=monthly_spend,
            sensitivities=sensitivities,
        )


def solve(
    plan: PlanInput,
    mode: str = "spend",
    *,
    retirement_age_years: float | None = None,
    monthly_spend: float | None = None,
    n_paths: int | None = None,
    jurisdiction: Jurisdiction | None = None,
    sensitivities: bool = True,
) -> SolveResult:
    """Solve for sustainable spend (Mode A) or earliest retirement age (Mode B).

    `mode="spend"` (Mode A) needs `retirement_age_years` (the primary's age) and returns the
    maximum real monthly spend meeting the success target. `mode="age"` (Mode B) needs
    `monthly_spend` and returns the earliest retirement age in years meeting the target.
    """
    return PlanSolver(plan, jurisdiction).solve(
        mode,
        retirement_age_years=retirement_age_years,
        monthly_spend=monthly_spend,
        n_paths=n_paths,
        sensitivities=sensitivities,
    )


def _solve(
    solver: _Solver,
    mode: str,
    *,
    retirement_age_years: float | None,
    monthly_spend: float | None,
    sensitivities: bool,
) -> SolveResult:
    plan = solver.plan
    target = plan.settings.success_target
    notes: list[str] = []
    sens: list[Sensitivity] = []

    if mode == "spend":
        if retirement_age_years is None:
            raise ValueError("mode 'spend' needs retirement_age_years")
        rm = solver.month_for_age(retirement_age_years)
        age = solver.age_for_month(rm)
        spend, best = solver.max_spend_mc(rm, hint=solver.last_spend)
        feasible = best >= target - 1e-12
        if feasible:
            solver.last_spend = spend
        det_spend = solver.max_spend_det(rm)
        if not feasible:
            notes.append(
                "Not feasible at this retirement age: even zero spending does not reach the "
                "success target."
            )
            if sensitivities:
                for years in (1, 2, -1):
                    alt_rm = solver.month_for_age(max(age + years, 0.0))
                    if alt_rm == rm or alt_rm >= solver.cal.n_months - 1:
                        continue
                    alt_spend, alt_best = solver.max_spend_mc(alt_rm)
                    alt_age = solver.age_for_month(alt_rm)
                    sens.append(
                        Sensitivity(
                            label=f"Retire {abs(years)} year{'s' if abs(years) > 1 else ''} "
                            f"{'later' if years > 0 else 'earlier'} ({alt_age:.1f})",
                            monthly_spend=alt_spend,
                            retirement_age_years=alt_age,
                            success_rate=alt_best,
                        )
                    )
        ev = solver.full_evaluation(rm, spend) if feasible else None
        return SolveResult(
            mode="spend",
            feasible=feasible,
            monthly_spend=spend,
            retirement_age_years=age,
            success_rate=ev.success_rate if ev is not None else best,
            target=target,
            deterministic_monthly_spend=det_spend,
            deterministic_retirement_age_years=age,
            best_success_rate=best,
            best_monthly_spend=spend,
            best_retirement_age_years=age,
            sensitivities=tuple(sens),
            evaluation=ev,
            notes=tuple(notes),
            assumptions=solver.assumptions(mode),
        )

    # Mode B
    if monthly_spend is None:
        raise ValueError("mode 'age' needs monthly_spend")
    rb, best_success = solver.min_age_mc(monthly_spend, hint=solver.last_month)
    feasible = rb is not None
    if rb is not None:
        solver.last_month = rb
    det_rb = solver.min_age_det(monthly_spend)
    _lo, hi = solver.age_bounds_months()
    if not feasible:
        best_age = solver.age_for_month(hi)
        notes.append(
            "Not feasible: even retiring at the latest allowed age does not reach the success "
            "target at this spending level."
        )
        if sensitivities:
            for pct in (10, 20):
                alt_spend = monthly_spend * (1.0 - pct / 100.0)
                alt_rb, alt_best = solver.min_age_mc(alt_spend)
                sens.append(
                    Sensitivity(
                        label=f"Spend {pct}% less (£{alt_spend:,.0f}/mo)",
                        monthly_spend=alt_spend,
                        retirement_age_years=(
                            solver.age_for_month(alt_rb) if alt_rb is not None else None
                        ),
                        success_rate=alt_best,
                    )
                )
        ev = None
        return SolveResult(
            mode="age",
            feasible=False,
            monthly_spend=monthly_spend,
            retirement_age_years=None,
            success_rate=best_success,
            target=target,
            deterministic_monthly_spend=monthly_spend,
            deterministic_retirement_age_years=(
                solver.age_for_month(det_rb) if det_rb is not None else None
            ),
            best_success_rate=best_success,
            best_monthly_spend=monthly_spend,
            best_retirement_age_years=best_age,
            sensitivities=tuple(sens),
            evaluation=ev,
            notes=tuple(notes),
            assumptions=solver.assumptions(mode),
        )

    assert rb is not None
    age = solver.age_for_month(rb)
    ev = solver.full_evaluation(rb, monthly_spend)
    if sensitivities:
        # Lever: retiring 1 year earlier at the same spend and its success rate.
        earlier_rb = solver.month_for_age(max(age - 1.0, 0.0))
        if earlier_rb < rb:
            sens.append(
                Sensitivity(
                    label=f"Retire 1 year earlier ({solver.age_for_month(earlier_rb):.1f})",
                    monthly_spend=monthly_spend,
                    retirement_age_years=solver.age_for_month(earlier_rb),
                    success_rate=solver.success(earlier_rb, monthly_spend),
                )
            )
    return SolveResult(
        mode="age",
        feasible=True,
        monthly_spend=monthly_spend,
        retirement_age_years=age,
        success_rate=ev.success_rate,
        target=target,
        deterministic_monthly_spend=monthly_spend,
        deterministic_retirement_age_years=(
            solver.age_for_month(det_rb) if det_rb is not None else None
        ),
        best_success_rate=solver.success(rb, monthly_spend),
        best_monthly_spend=monthly_spend,
        best_retirement_age_years=age,
        sensitivities=tuple(sens),
        evaluation=ev,
        notes=tuple(notes),
        assumptions=solver.assumptions(mode),
    )
