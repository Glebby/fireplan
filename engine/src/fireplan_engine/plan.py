"""Deterministic streams and the yearly tax-aware withdrawal plan (ADR 0007).

All amounts are real (today's pounds).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from fireplan_engine.calendar import Calendar, add_months
from fireplan_engine.jurisdiction.base import YearRules
from fireplan_engine.model import (
    Anchor,
    Frequency,
    PlanError,
    PlanInput,
    PotWrapper,
    SpendingMode,
    StreamKind,
)

FloatArray = npt.NDArray[np.float64]
CASH, GIA, ISA, LISA, PENSION = (
    PotWrapper.CASH,
    PotWrapper.GIA,
    PotWrapper.ISA,
    PotWrapper.LISA,
    PotWrapper.PENSION,
)
PAYOUT_WRAPPERS = (CASH, ISA, LISA, PENSION)
# Unfunded need below a penny is floating-point residue from drawing a pot exactly to zero,
# not a failure. (A 1e-9 tolerance flagged such paths as failed while other pots still held
# thousands, which also broke the per-path monotonicity the solver relies on.)
SHORTFALL_TOL = 0.01


def spending_ratio(plan: PlanInput, age: float, retirement_age: float) -> float:
    sp = plan.spending
    if sp.mode == SpendingMode.DECLINE:
        years = max(0.0, age - retirement_age)
        return float(max(0.0, 1.0 - sp.decline_rate) ** years)
    ratio = sp.phases[0].ratio
    for ph in sp.phases:
        if age >= ph.from_age_years:
            ratio = ph.ratio
    care = sp.care
    if care is not None and care.from_age_years <= age < care.from_age_years + care.years:
        ratio += care.extra_ratio
    return max(0.0, ratio)


@dataclass(slots=True)
class YearStreams:
    tax_year: int
    months: list[int]
    spend_ratio: FloatArray  # (k,) spending profile ratio per month (zeroed when not retired)
    outflow: FloatArray  # (k,) one-off outflows
    inflow: FloatArray  # (k, n_pots) one-off inflows
    contrib: FloatArray  # (k, n_pots) contributions
    income: FloatArray  # (k, n_people) gross taxable stream income
    employment: FloatArray  # (k, n_people) employment income (part of income)
    retired: np.ndarray  # (k,) bool: primary is retired in this month
    retired_float: FloatArray  # (k,) 1.0 when retired else 0.0
    income_month: FloatArray  # (k,) post-retirement stream income per month
    income_totals: FloatArray  # (n_people,) post-retirement stream income for the tax year
    rules: tuple[YearRules, ...]  # per person
    need_other: FloatArray  # (k,) outflow - income_month
    base_tax: float  # income tax + NI on the year's post-retirement stream income
    gross_stream: float  # all post-retirement stream income, before tax
    taxable_stream: float  # the taxable part of it
    access: tuple[np.ndarray, ...]  # per pot: (k,) bool accessible in each month
    avail_frac: FloatArray  # (n_pots,) share of the year's months the pot is accessible
    access_float: tuple[FloatArray, ...]  # per pot: access as 0/1 floats
    access_norm: tuple[FloatArray, ...]  # per pot: access normalised over the year's months
    access_const: tuple[bool, ...]  # per pot: accessible in every (or no) month of the year
    spend_ratio_sum: float
    need_other_sum: float
    retired_count: float
    essential_monthly: float
    add_all: FloatArray  # (k, n_pots) contributions + one-off inflows
    add_rows: tuple[bool, ...]  # per month: any add in that month
    add_is_const: bool  # every month has the same add vector
    add_is_zero: bool  # no adds in any month
    add_const: FloatArray  # (n_pots,) the constant add vector (first month if not const)
    uniform_need: bool  # spend ratio and need_other are constant across the year
    uniform_need_essential: bool  # retired flag and need_other are constant across the year

    def total_need(self, spend_monthly: float, essential_only: bool) -> float:
        if essential_only:
            return self.retired_count * self.essential_monthly + self.need_other_sum + self.base_tax
        return spend_monthly * self.spend_ratio_sum + self.need_other_sum + self.base_tax


@dataclass(frozen=True, slots=True)
class _YearStatic:
    """Per-tax-year structure that does not depend on the retirement month."""

    months: list[int]
    access: tuple[np.ndarray, ...]
    access_float: tuple[FloatArray, ...]
    access_norm: tuple[FloatArray, ...]
    access_const: tuple[bool, ...]
    avail_frac: FloatArray
    rules: tuple[YearRules, ...]
    above_spa: tuple[bool, ...]


def pot_access_month(plan: PlanInput, cal: Calendar, pi: int) -> int | None:
    pot = plan.pots[pi]
    birth = cal.people[pot.owner_id].birth_date
    if pot.wrapper == PENSION:
        return cal.month_of(cal.jur.pension_access_date(birth))
    if pot.wrapper == LISA:
        return cal.month_of(add_months(birth, cal.jur.lisa_access_age_years * 12))
    return None


class StreamPlanner:
    """Builds `YearStreams` per retirement month."""

    def __init__(self, plan: PlanInput, cal: Calendar) -> None:
        self.plan = plan
        self.cal = cal
        self.n_pots = len(plan.pots)
        self.n_people = len(plan.people)
        self.pot_idx = {p.id: i for i, p in enumerate(plan.pots)}
        self.person_idx = {p.id: i for i, p in enumerate(plan.people)}
        self.death_month: int | None = None
        self.dead_idx: int | None = None
        if plan.survivor is not None:
            dead = plan.survivor.person_id
            self.dead_idx = self.person_idx[dead]
            birth = cal.people[dead].birth_date
            self.death_month = cal.month_of(
                add_months(birth, round(plan.survivor.death_age_years * 12))
            )
        self.sink = self._sink()
        self.access_month = [pot_access_month(plan, cal, pi) for pi in range(self.n_pots)]
        self._cache: dict[int, dict[int, YearStreams]] = {}
        self._build_static()

    def _build_static(self) -> None:
        """Retirement-independent per-month and per-year structure (built once)."""
        plan = self.plan
        cal = self.cal
        n = cal.n_months
        self.primary_ages = cal.ages(plan.primary_person_id)
        surv = np.ones(n)
        if self.death_month is not None:
            surv[self.death_month :] = plan.spending.survivor_ratio
        self.survivor_scale = surv
        if plan.spending.mode == SpendingMode.PHASES:
            self.phase_ratio: FloatArray | None = np.array(
                [spending_ratio(plan, float(a), 0.0) for a in self.primary_ages.tolist()]
            )
        else:
            self.phase_ratio = None
        self.year_starts = np.array(
            [cal.month_range_of_year[ty][0] for ty in cal.tax_years], dtype=np.int64
        )
        months_arr = np.arange(n)
        self._static: dict[int, _YearStatic] = {}
        for ty in cal.tax_years:
            s, e = cal.month_range_of_year[ty]
            k = e - s
            months = list(range(s, e))
            access: list[np.ndarray] = []
            access_float: list[FloatArray] = []
            access_norm: list[FloatArray] = []
            access_const: list[bool] = []
            avail_frac = np.zeros(self.n_pots)
            for pi in range(self.n_pots):
                first_month = self.access_month[pi]
                mask = (
                    np.ones(k, dtype=bool)
                    if first_month is None
                    else months_arr[s:e] >= first_month
                )
                mask_f = mask.astype(float)
                n_acc = float(mask_f.sum())
                frac = n_acc / k if k else 0.0
                access.append(mask)
                access_float.append(mask_f)
                # Normalise over accessible months so the weights sum to one over the year.
                access_norm.append(mask_f / n_acc if n_acc > 0.0 else mask_f)
                access_const.append(frac == 1.0 or frac == 0.0)
                avail_frac[pi] = frac
            first_date = cal.date_of(s)
            self._static[ty] = _YearStatic(
                months=months,
                access=tuple(access),
                access_float=tuple(access_float),
                access_norm=tuple(access_norm),
                access_const=tuple(access_const),
                avail_frac=avail_frac,
                rules=tuple(cal.rules(p.id, ty) for p in plan.people),
                above_spa=tuple(
                    first_date >= cal.jur.state_pension_date(p.birth_date) for p in plan.people
                ),
            )

    def _sink(self) -> int | None:
        primary = self.plan.primary_person_id
        for want in (GIA, ISA, CASH):
            for i, pot in enumerate(self.plan.pots):
                if pot.owner_id == primary and pot.wrapper == want:
                    return i
        for want in (GIA, ISA, CASH):
            for i, pot in enumerate(self.plan.pots):
                if pot.wrapper == want:
                    return i
        return None

    def resolve(self, anchor: Anchor | None, retirement_month: int, default: int) -> int:
        return self.cal.resolve_anchor(anchor, default, retirement_month)

    def years(self, retirement_month: int) -> dict[int, YearStreams]:
        rm = max(0, min(self.cal.n_months - 1, retirement_month))
        cached = self._cache.get(rm)
        if cached is not None:
            return cached
        plan = self.plan
        cal = self.cal
        n = cal.n_months
        if self.phase_ratio is not None:
            spend_ratio = self.phase_ratio * self.survivor_scale
        else:
            ret_age = float(self.primary_ages[rm])
            years_since = np.maximum(self.primary_ages - ret_age, 0.0)
            base = max(0.0, 1.0 - plan.spending.decline_rate)
            spend_ratio = np.power(base, years_since) * self.survivor_scale
        outflow = np.zeros(n)
        inflow = np.zeros((n, self.n_pots))
        contrib = np.zeros((n, self.n_pots))
        income = np.zeros((n, self.n_people))  # taxable
        untaxed = np.zeros((n, self.n_people))  # income streams marked not taxable
        employment = np.zeros((n, self.n_people))
        death = self.death_month
        dead = self.dead_idx
        for s in plan.streams:
            first = max(0, min(n, self.resolve(s.start, rm, 0)))
            end = max(first, min(n, self.resolve(s.end, rm, n)))
            owner = self.person_idx.get(s.person_id) if s.person_id else None
            if s.kind == StreamKind.ONE_OFF:
                if first >= n:
                    continue
                amt = s.amount
                if death is not None and owner is not None and owner == dead and first >= death:
                    amt *= s.survivor_fraction
                if amt < 0:
                    outflow[first] += -amt
                elif amt > 0:
                    pi = self.pot_idx[s.target_pot_id] if s.target_pot_id else self.sink
                    if pi is not None:
                        inflow[first, pi] += amt
                continue
            if end <= first:
                continue
            if s.frequency == Frequency.ONCE:
                end = first + 1
            monthly = s.amount / 12.0 if s.frequency == Frequency.ANNUAL else s.amount
            ms = np.arange(first, end, dtype=np.float64)
            if s.real_growth != 0.0:
                amts = monthly * np.power(1.0 + s.real_growth, ms / 12.0)
            else:
                amts = np.full(end - first, monthly)
            if death is not None and owner is not None and owner == dead and death < end:
                amts[max(0, death - first) :] *= s.survivor_fraction
            if s.kind == StreamKind.CONTRIBUTION:
                if s.target_pot_id is None:
                    raise PlanError(f"stream {s.id}: contribution without target pot")
                contrib[first:end, self.pot_idx[s.target_pot_id]] += amts
            else:
                pi = owner if owner is not None else self.person_idx[plan.primary_person_id]
                if not s.taxable:
                    untaxed[first:end, pi] += amts
                    continue
                income[first:end, pi] += amts
                if s.kind == StreamKind.EMPLOYMENT:
                    employment[first:end, pi] += amts

        # Whole-grid vectors, then per-year reductions (tax years are contiguous month ranges).
        retired_all = np.arange(n) >= rm
        retired_f_all = retired_all.astype(np.float64)
        inc_ret = income * retired_f_all[:, None]
        emp_ret = employment * retired_f_all[:, None]
        unt_ret = untaxed * retired_f_all[:, None]
        income_month_all = inc_ret.sum(axis=1) + unt_ret.sum(axis=1)
        untaxed_year = np.add.reduceat(unt_ret.sum(axis=1), self.year_starts).tolist()
        spend_all = spend_ratio * retired_f_all
        need_other_all = outflow - income_month_all
        add_all_all = contrib + inflow
        add_rows_all = (add_all_all != 0.0).any(axis=1).tolist()
        starts = self.year_starts
        inc_year = np.add.reduceat(inc_ret, starts, axis=0).tolist()
        emp_year = np.add.reduceat(emp_ret, starts, axis=0).tolist()
        spend_sum = np.add.reduceat(spend_all, starts).tolist()
        need_sum = np.add.reduceat(need_other_all, starts).tolist()
        ret_cnt = np.add.reduceat(retired_f_all, starts).tolist()
        spend_rng = (
            np.maximum.reduceat(spend_all, starts) - np.minimum.reduceat(spend_all, starts)
        ).tolist()
        need_rng = (
            np.maximum.reduceat(need_other_all, starts)
            - np.minimum.reduceat(need_other_all, starts)
        ).tolist()
        ret_rng = (
            np.maximum.reduceat(retired_f_all, starts) - np.minimum.reduceat(retired_f_all, starts)
        ).tolist()
        # A plan may have no pots at all (income streams only): nothing to add to.
        add_rng = (
            (
                np.maximum.reduceat(add_all_all, starts, axis=0)
                - np.minimum.reduceat(add_all_all, starts, axis=0)
            )
            .max(axis=1)
            .tolist()
            if self.n_pots
            else [0.0] * len(starts)
        )
        essential = plan.spending.essential_monthly

        out: dict[int, YearStreams] = {}
        for yi, ty in enumerate(cal.tax_years):
            y0, y1 = cal.month_range_of_year[ty]
            st = self._static[ty]
            base_tax = 0.0
            gross_stream = 0.0
            inc_row = inc_year[yi]
            emp_row = emp_year[yi]
            for pidx in range(self.n_people):
                g = float(inc_row[pidx])
                emp = float(emp_row[pidx])
                prules = st.rules[pidx]
                if g > 0.0:
                    base_tax += prules.income_tax.tax(g)
                if emp > 0.0 and not st.above_spa[pidx]:
                    base_tax += prules.employment_ni.tax(emp)
                gross_stream += g
            add_all = add_all_all[y0:y1]
            add_rows = tuple(add_rows_all[y0:y1])
            k = y1 - y0
            single = k <= 1
            out[ty] = YearStreams(
                tax_year=ty,
                months=st.months,
                spend_ratio=spend_all[y0:y1],
                outflow=outflow[y0:y1],
                inflow=inflow[y0:y1],
                contrib=contrib[y0:y1],
                income=income[y0:y1],
                employment=employment[y0:y1],
                retired=retired_all[y0:y1],
                retired_float=retired_f_all[y0:y1],
                income_month=income_month_all[y0:y1],
                income_totals=np.array(inc_row, dtype=np.float64),
                rules=st.rules,
                need_other=need_other_all[y0:y1],
                base_tax=base_tax,
                gross_stream=gross_stream + float(untaxed_year[yi]),
                taxable_stream=gross_stream,
                access=st.access,
                avail_frac=st.avail_frac,
                access_float=st.access_float,
                access_norm=st.access_norm,
                access_const=st.access_const,
                spend_ratio_sum=float(spend_sum[yi]),
                need_other_sum=float(need_sum[yi]),
                retired_count=float(ret_cnt[yi]),
                essential_monthly=essential,
                add_all=add_all,
                add_rows=add_rows,
                add_is_const=single or add_rng[yi] == 0.0,
                add_is_zero=not any(add_rows),
                add_const=add_all[0].copy() if k else np.zeros(self.n_pots),
                uniform_need=single or (spend_rng[yi] <= 1e-12 and need_rng[yi] <= 1e-12),
                uniform_need_essential=single or (ret_rng[yi] <= 1e-12 and need_rng[yi] <= 1e-12),
            )
        self._cache[rm] = out
        return out


# --- withdrawal-order heuristic --------------------------------------------------------------


@dataclass(slots=True)
class WithdrawalPlan:
    lsa_taken: FloatArray  # (paths, people) share of the lump sum allowance used this year
    gross: FloatArray  # (paths, pots)
    weights: FloatArray  # (k, pots)
    pension_tax: FloatArray  # (paths,)
    cgt: FloatArray  # (paths,)
    unfunded: FloatArray  # (paths,)
    surplus_month: FloatArray  # (k,)
    surplus_pot: int | None
    uniform_weights: bool  # every month has the same withdrawal weight per pot
    draw_by_wrapper: dict[str, float]
    spending_total: float
    outflow_total: float
    contributions_total: float
    inflows_total: float


@dataclass(slots=True)
class _PersonState:
    base_income: float
    rules: YearRules
    taxable_pension: FloatArray
    lsa: FloatArray
    exempt: FloatArray
    cgt_basic_used: FloatArray


@dataclass(slots=True)
class _ScalarState:
    """Per-person tax state for the unlimited-pot scalar plan (plain Python floats)."""

    base_income: float
    rules: YearRules
    taxable_pension: float = 0.0
    lsa: float = 0.0
    exempt: float = 0.0
    cgt_basic_used: float = 0.0


@dataclass(slots=True)
class ScalarPlan:
    """Withdrawal plan when every accessible pot is large enough (path-independent)."""

    gross: FloatArray  # (n_pots,)
    weights: dict[int, FloatArray]  # pot -> (k,) monthly weights over used pots
    uniform_rows: bool  # every used pot has a constant monthly weight
    unfunded: float  # total need no accessible pot can ever fund (0 normally)
    lsa_taken: tuple[float, ...]  # per person: share of the lump sum allowance used this year


class WithdrawalPlanner:
    """Plans one tax year's withdrawals across all paths (withdrawal-order heuristic)."""

    def __init__(self, plan: PlanInput, cal: Calendar) -> None:
        self.plan = plan
        self.cal = cal
        self.n_pots = len(plan.pots)
        self.owners = [p.owner_id for p in plan.pots]
        self.wrappers = [p.wrapper for p in plan.pots]
        self.person_idx = {p.id: i for i, p in enumerate(plan.people)}
        self.owner_idx = [self.person_idx[p.owner_id] for p in plan.pots]
        self.n_people = len(plan.people)
        self.free_fraction = float(cal.jur.pension_tax_free_fraction)
        self.inv_taxable = 1.0 / (1.0 - self.free_fraction)
        self.gain = [
            max(0.0, 1.0 - (p.cost_basis if p.cost_basis is not None else p.value) / p.value)
            if p.wrapper == GIA and p.value > 0
            else 0.0
            for p in plan.pots
        ]
        self.pension_pot_of: list[int | None] = []
        for p in plan.people:
            found = None
            for i, pot in enumerate(plan.pots):
                if pot.owner_id == p.id and pot.wrapper == PENSION:
                    found = i
                    break
            self.pension_pot_of.append(found)
        self.gia_pots = [i for i, p in enumerate(plan.pots) if p.wrapper == GIA]
        self.pots_by_wrapper: dict[PotWrapper, list[int]] = {
            w: [i for i, p in enumerate(plan.pots) if p.wrapper == w] for w in PAYOUT_WRAPPERS
        }
        self.sink = self._sink()
        self._scalar_cache: dict[tuple[int, float, bool, tuple[float, ...]], ScalarPlan] = {}

    def _sink(self) -> int | None:
        primary = self.plan.primary_person_id
        for want in (GIA, ISA, CASH):
            for i, pot in enumerate(self.plan.pots):
                if pot.owner_id == primary and pot.wrapper == want:
                    return i
        return None

    # -- closed-form gross-up inversions --------------------------------------------------------

    def _pension_take(
        self,
        pi: int,
        target_net: FloatArray,
        cap: FloatArray,
        state: _PersonState,
        gross: FloatArray,
        tax_out: FloatArray,
    ) -> FloatArray:
        """Draw up to `target_net` net (capped by gross `cap`) from pension pot `pi`."""
        sched = state.rules.income_tax
        f = self.free_fraction
        inv = self.inv_taxable
        base = state.base_income + state.taxable_pension
        lsa = state.lsa
        want = np.maximum(target_net, 0.0)
        tax_base = sched.tax_array(base)
        # Region A: the 25 % tax-free part stays within the remaining LSA.
        x_a = sched.invert_affine(want + base * inv - tax_base, 1.0 - f)
        g_a = (x_a - base) * inv
        fit = g_a * f <= lsa + 1e-9
        if fit.all():
            g_need = g_a
        elif not fit.any():
            x_b = sched.invert_affine(want + base - lsa - tax_base, 1.0)
            g_need = x_b - base + lsa
        else:
            g_need = np.empty_like(g_a)
            g_need[fit] = g_a[fit]
            m = ~fit
            x_b = sched.invert_affine(want[m] + base[m] - lsa[m] - tax_base[m], 1.0)
            g_need[m] = x_b - base[m] + lsa[m]
        np.maximum(g_need, 0.0, out=g_need)
        cap_pos = np.maximum(cap, 0.0)
        capped = g_need > cap_pos
        g = np.minimum(g_need, cap_pos)
        free = np.minimum(g * f, lsa)
        taxable_add = g - free
        tax: FloatArray
        if capped.any():
            tax = np.where(capped, sched.tax_array(base + taxable_add) - tax_base, g - want)
        else:
            # An uncapped draw delivers exactly `want` net, so tax = gross - net.
            tax = g - want
        gross[:, pi] += g
        tax_out += tax
        state.taxable_pension += taxable_add
        state.lsa = lsa - free
        return g - tax

    def _gia_take(
        self,
        pi: int,
        target_net: FloatArray,
        avail: FloatArray,
        state: _PersonState,
        gross: FloatArray,
        tax_out: FloatArray,
    ) -> FloatArray:
        gain_f = self.gain[pi]
        cg = state.rules.capital_gains
        target = np.maximum(target_net, 0.0)
        base = state.base_income + state.taxable_pension
        basic_room = np.maximum(cg.basic_band_top - base - state.cgt_basic_used, 0.0)
        if gain_f > 0.0:
            low, high = cg.lower_rate, cg.higher_rate
            exempt = state.exempt
            g0 = exempt / gain_f
            g1 = (exempt + basic_room) / gain_f
            net1 = g1 - low * basic_room
            g_mid = (target - low * exempt) / (1.0 - low * gain_f)
            g_high = (target - high * exempt - (high - low) * basic_room) / (1.0 - high * gain_f)
            g_need = np.where(target <= g0, target, np.where(target <= net1, g_mid, g_high))
            g_need = np.maximum(g_need, 0.0)
        else:
            g_need = target
        g = np.minimum(g_need, np.maximum(avail, 0.0))
        gain = g * gain_f
        taxable_gain = np.maximum(gain - state.exempt, 0.0)
        within = np.minimum(taxable_gain, basic_room)
        tax = cg.lower_rate * within + cg.higher_rate * (taxable_gain - within)
        gross[:, pi] += g
        tax_out += tax
        state.exempt = np.maximum(state.exempt - gain, 0.0)
        state.cgt_basic_used += within
        return np.asarray(g - tax, dtype=np.float64)

    # -- scalar unlimited-pot plan (fast path for fully funded paths) ---------------------------

    def _pension_take_scalar(
        self,
        pi: int,
        target_net: float,
        cap: float | None,
        state: _ScalarState,
        gross: list[float],
    ) -> float:
        sched = state.rules.income_tax
        f = self.free_fraction
        inv = self.inv_taxable
        base = state.base_income + state.taxable_pension
        lsa = state.lsa
        want = target_net if target_net > 0.0 else 0.0
        tax_base = sched.tax(base)
        x_a = sched.invert_scalar(want + base * inv - tax_base, 1.0 - f)
        g_a = (x_a - base) * inv
        if g_a * f <= lsa + 1e-9:
            g_need = g_a
        else:
            x_b = sched.invert_scalar(want + base - lsa - tax_base, 1.0)
            g_need = x_b - base + lsa
        if g_need < 0.0:
            g_need = 0.0
        if cap is None:
            g = g_need
            capped = False
        else:
            cap_pos = cap if cap > 0.0 else 0.0
            capped = g_need > cap_pos
            g = g_need if g_need < cap_pos else cap_pos
        free = g * f
        if free > lsa:
            free = lsa
        taxable_add = g - free
        if capped:
            tax = sched.tax(base + taxable_add) - tax_base
        else:
            tax = g - want
        gross[pi] += g
        state.taxable_pension += taxable_add
        state.lsa = lsa - free
        return g - tax

    def _gia_take_scalar(
        self,
        pi: int,
        target_net: float,
        state: _ScalarState,
        gross: list[float],
    ) -> float:
        gain_f = self.gain[pi]
        cg = state.rules.capital_gains
        target = target_net if target_net > 0.0 else 0.0
        base = state.base_income + state.taxable_pension
        basic_room = cg.basic_band_top - base - state.cgt_basic_used
        if basic_room < 0.0:
            basic_room = 0.0
        if gain_f > 0.0:
            low, high = cg.lower_rate, cg.higher_rate
            exempt = state.exempt
            g0 = exempt / gain_f
            g1 = (exempt + basic_room) / gain_f
            net1 = g1 - low * basic_room
            g_mid = (target - low * exempt) / (1.0 - low * gain_f)
            g_high = (target - high * exempt - (high - low) * basic_room) / (1.0 - high * gain_f)
            if target <= g0:
                g_need = target
            elif target <= net1:
                g_need = g_mid
            else:
                g_need = g_high
            if g_need < 0.0:
                g_need = 0.0
        else:
            g_need = target
        g = g_need
        gain = g * gain_f
        taxable_gain = gain - state.exempt
        if taxable_gain < 0.0:
            taxable_gain = 0.0
        within = taxable_gain if taxable_gain < basic_room else basic_room
        tax = cg.lower_rate * within + cg.higher_rate * (taxable_gain - within)
        gross[pi] += g
        rem_exempt = state.exempt - gain
        state.exempt = rem_exempt if rem_exempt > 0.0 else 0.0
        state.cgt_basic_used += within
        return g - tax

    def scalar_plan(
        self,
        ys: YearStreams,
        spend_monthly: float,
        essential_only: bool,
        lsa_used: tuple[float, ...] = (),
    ) -> ScalarPlan:
        """Plan a tax year assuming every accessible pot is unlimited.

        Paths that can fund this plan in full and safely follow it verbatim; the rest go
        through the vectorised `plan_year`. Cached per YearStreams object, spend and the
        lump sum allowance already used (identical for every path that took this route).
        """
        key = (id(ys), spend_monthly, essential_only, lsa_used)
        cached = self._scalar_cache.get(key)
        if cached is not None:
            return cached
        n_pots = self.n_pots
        no_lsa = (0.0,) * self.n_people
        spend_total = (
            ys.essential_monthly * ys.retired_count
            if essential_only
            else spend_monthly * ys.spend_ratio_sum
        )
        total_need = spend_total + ys.need_other_sum + ys.base_tax
        zero_gross = np.zeros(n_pots)
        if total_need <= 1e-9:
            plan = ScalarPlan(
                gross=zero_gross, weights={}, uniform_rows=True, unfunded=0.0, lsa_taken=no_lsa
            )
            self._scalar_cache[key] = plan
            return plan

        gross_list = [0.0] * n_pots
        remaining = total_need
        eps = 1e-9
        af = ys.avail_frac
        lsa_start = [
            float(ys.rules[pidx].lump_sum_allowance)
            * min(1.0, max(0.0, 1.0 - (lsa_used[pidx] if lsa_used else 0.0)))
            for pidx in range(self.n_people)
        ]
        states = [
            _ScalarState(
                base_income=float(ys.income_totals[pidx]),
                rules=ys.rules[pidx],
                lsa=lsa_start[pidx],
                exempt=float(ys.rules[pidx].capital_gains.annual_exempt),
            )
            for pidx in range(self.n_people)
        ]
        f = self.free_fraction
        inv = self.inv_taxable
        for level in range(2):
            if remaining <= eps:
                break
            for pidx, p_idx in enumerate(self.pension_pot_of):
                if p_idx is None or float(af[p_idx]) <= 0.0:
                    continue
                if remaining <= eps:
                    break
                st = states[pidx]
                base = st.base_income + st.taxable_pension
                target = st.rules.pension_fill_levels[level]
                if base >= target - eps:
                    continue
                room = target - base
                if room < 0.0:
                    room = 0.0
                g_room = room * inv
                if g_room * f > st.lsa:
                    g_room = room + st.lsa
                if g_room <= 0.0:
                    continue
                net = self._pension_take_scalar(p_idx, remaining, g_room, st, gross_list)
                remaining -= net
                if remaining <= 0.0:
                    remaining = 0.0
                elif remaining <= eps:
                    remaining = 0.0
        for p_idx in self.gia_pots:
            if remaining <= eps:
                break
            if float(af[p_idx]) <= 0.0:
                continue
            st = states[self.owner_idx[p_idx]]
            net = self._gia_take_scalar(p_idx, remaining, st, gross_list)
            remaining -= net
            if remaining <= 0.0:
                remaining = 0.0
            elif remaining <= eps:
                remaining = 0.0
        for want_wrapper in PAYOUT_WRAPPERS:
            if remaining <= eps:
                break
            for p_idx in self.pots_by_wrapper[want_wrapper]:
                if remaining <= eps:
                    break
                if float(af[p_idx]) <= 0.0:
                    continue
                if want_wrapper == PENSION:
                    st = states[self.owner_idx[p_idx]]
                    net = self._pension_take_scalar(p_idx, remaining, None, st, gross_list)
                    remaining -= net
                    if remaining <= 0.0:
                        remaining = 0.0
                    elif remaining <= eps:
                        remaining = 0.0
                else:
                    gross_list[p_idx] += remaining
                    remaining = 0.0

        unfunded = remaining if remaining > 0.0 else 0.0
        gross = np.array(gross_list, dtype=np.float64)
        lsa_taken = tuple(
            (lsa_start[p] - states[p].lsa) / float(ys.rules[p].lump_sum_allowance)
            if float(ys.rules[p].lump_sum_allowance) > 0.0
            else 0.0
            for p in range(self.n_people)
        )
        if unfunded > SHORTFALL_TOL:
            plan = ScalarPlan(
                gross=gross, weights={}, uniform_rows=True, unfunded=unfunded, lsa_taken=lsa_taken
            )
            self._scalar_cache[key] = plan
            return plan

        k = len(ys.months)
        used = [(p, float(gross[p])) for p in range(n_pots) if gross[p] > 0.0]
        uniform_mode = ys.uniform_need_essential if essential_only else ys.uniform_need
        need_w: FloatArray | None = None
        if not uniform_mode:
            spend_month = (
                ys.retired_float * ys.essential_monthly
                if essential_only
                else ys.spend_ratio * spend_monthly
            )
            nw = np.maximum(spend_month + ys.need_other, 0.0)
            if float(nw.sum()) > 0.0:
                need_w = nw
        weights: dict[int, FloatArray] = {}
        uniform_rows = True
        for p, _g in used:
            if uniform_mode or need_w is None:
                if ys.access_const[p] and float(af[p]) > 0.0:
                    row = np.full(k, 1.0 / k)
                else:
                    row = ys.access_norm[p]
            else:
                w = need_w * ys.access_float[p]
                s = float(w.sum())
                if s <= 0.0:
                    row = ys.access_norm[p]
                else:
                    row = w / s
            weights[p] = row
            if k > 1 and float(row.max() - row.min()) > 1e-12:
                uniform_rows = False
        plan = ScalarPlan(
            gross=gross,
            weights=weights,
            uniform_rows=uniform_rows,
            unfunded=0.0,
            lsa_taken=lsa_taken,
        )
        if len(self._scalar_cache) > 4096:
            self._scalar_cache.clear()
        self._scalar_cache[key] = plan
        return plan

    # -- the yearly plan -----------------------------------------------------------------------

    def plan_year(
        self,
        ys: YearStreams,
        pots: FloatArray,
        spend_monthly: float,
        essential_only: bool,
        lsa_used: FloatArray | None = None,
    ) -> WithdrawalPlan:
        """Plan one tax year for every path.

        `lsa_used` is the (paths, people) share of each person's lump sum allowance already
        used in earlier years (the allowance is lifetime and frozen in nominal terms, so the
        used *share* carries over while its real value erodes).
        """
        n_paths = pots.shape[0]
        k = len(ys.months)
        n_pots = self.n_pots
        spend_total = (
            ys.essential_monthly * ys.retired_count
            if essential_only
            else spend_monthly * ys.spend_ratio_sum
        )
        total_need = spend_total + ys.need_other_sum + ys.base_tax
        if total_need <= 1e-9:
            surplus = np.full(k, max(0.0, -total_need) / k)
            return WithdrawalPlan(
                lsa_taken=np.zeros((n_paths, self.n_people)),
                gross=np.zeros((n_paths, n_pots)),
                weights=np.zeros((k, n_pots)),
                pension_tax=np.zeros(n_paths),
                cgt=np.zeros(n_paths),
                unfunded=np.zeros(n_paths),
                surplus_month=surplus,
                surplus_pot=self.sink,
                uniform_weights=True,
                draw_by_wrapper={},
                spending_total=spend_total,
                outflow_total=float(ys.outflow.sum()),
                contributions_total=float(ys.contrib.sum()),
                inflows_total=float(ys.inflow.sum()),
            )

        gross = np.zeros((n_paths, n_pots))
        weights = np.zeros((k, n_pots))
        remaining = np.full(n_paths, total_need)
        pension_tax = np.zeros(n_paths)
        cgt = np.zeros(n_paths)

        states: list[_PersonState] = []
        lsa_start: list[FloatArray] = []
        for pidx in range(self.n_people):
            prules = ys.rules[pidx]
            lsa0 = np.full(n_paths, float(prules.lump_sum_allowance))
            if lsa_used is not None:
                lsa0 *= np.clip(1.0 - lsa_used[:, pidx], 0.0, 1.0)
            lsa_start.append(lsa0)
            states.append(
                _PersonState(
                    base_income=float(ys.income_totals[pidx]),
                    rules=prules,
                    taxable_pension=np.zeros(n_paths),
                    lsa=lsa0.copy(),
                    exempt=np.full(n_paths, prules.capital_gains.annual_exempt),
                    cgt_basic_used=np.zeros(n_paths),
                )
            )

        # Available value per pot for the year.
        avail_val: list[FloatArray | None] = []
        af_arr = ys.avail_frac
        for pi in range(n_pots):
            af = float(af_arr[pi])
            if af <= 0.0:
                avail_val.append(None)
            else:
                p = np.maximum(pots[:, pi], 0.0)
                if af != 1.0:
                    p = p * af
                avail_val.append(p)

        drawn = [False] * n_pots
        eps = 1e-9

        # 1. Pension fills: personal allowance, then top of the basic-rate band.
        f = self.free_fraction
        inv = self.inv_taxable
        for level in range(2):
            for pidx, p_idx in enumerate(self.pension_pot_of):
                if p_idx is None:
                    continue
                av = avail_val[p_idx]
                if av is None:
                    continue
                if float(remaining.max()) <= eps:
                    break
                st = states[pidx]
                base = st.base_income + st.taxable_pension
                target = st.rules.pension_fill_levels[level]
                if float(base.min()) >= target - eps:
                    continue
                room = target - base
                np.maximum(room, 0.0, out=room)
                g_room = room * inv
                binds = g_room * f > st.lsa
                if binds.any():
                    g_room = np.where(binds, room + st.lsa, g_room)
                # Cap by what is left in the pot after earlier draws this year.
                np.minimum(g_room, av - gross[:, p_idx], out=g_room)
                received = self._pension_take(p_idx, remaining, g_room, st, gross, pension_tax)
                drawn[p_idx] = True
                remaining -= received
                np.maximum(remaining, 0.0, out=remaining)

        # 2. GIA pots, in plan order (CGT each owner's gains).
        for pi in self.gia_pots:
            av = avail_val[pi]
            if av is None:
                continue
            if float(remaining.max()) <= eps:
                break
            st = states[self.owner_idx[pi]]
            received = self._gia_take(pi, remaining, av, st, gross, cgt)
            drawn[pi] = True
            remaining -= received
            np.maximum(remaining, 0.0, out=remaining)

        # 3. Tax-free wrappers and then remaining pension, pot by pot.
        for want_wrapper in PAYOUT_WRAPPERS:
            for pi in self.pots_by_wrapper[want_wrapper]:
                av = avail_val[pi]
                if av is None:
                    continue
                if float(remaining.max()) <= eps:
                    break
                if want_wrapper == PENSION:
                    st = states[self.owner_idx[pi]]
                    net = self._pension_take(
                        pi, remaining, av - gross[:, pi], st, gross, pension_tax
                    )
                    remaining -= net
                    np.maximum(remaining, 0.0, out=remaining)
                else:
                    take = np.minimum(remaining, av - gross[:, pi])
                    np.maximum(take, 0.0, out=take)
                    gross[:, pi] += take
                    remaining -= take
                    np.maximum(remaining, 0.0, out=remaining)
                drawn[pi] = True

        unfunded = np.maximum(remaining, 0.0)

        # Monthly weights: need-weighted, restricted to accessible months.
        uniform = True
        uniform_mode = ys.uniform_need_essential if essential_only else ys.uniform_need
        need_w: FloatArray | None = None
        if uniform_mode:
            for pi in range(n_pots):
                if not drawn[pi]:
                    continue
                if ys.access_const[pi] and float(af_arr[pi]) > 0.0:
                    weights[:, pi] = 1.0 / k
                else:
                    weights[:, pi] = ys.access_norm[pi]
                    uniform = False
        else:
            spend_month = (
                ys.retired_float * ys.essential_monthly
                if essential_only
                else ys.spend_ratio * spend_monthly
            )
            need_w = np.maximum(spend_month + ys.need_other, 0.0)
            if float(need_w.sum()) <= 0.0:
                need_w = None
            if need_w is None:
                for pi in range(n_pots):
                    if not drawn[pi]:
                        continue
                    if ys.access_const[pi] and float(af_arr[pi]) > 0.0:
                        weights[:, pi] = 1.0 / k
                    else:
                        weights[:, pi] = ys.access_norm[pi]
                        uniform = False
            else:
                for pi in range(n_pots):
                    if not drawn[pi]:
                        continue
                    w = need_w * ys.access_float[pi]
                    s = float(w.sum())
                    if s <= 0.0:
                        row = ys.access_norm[pi]
                        uniform = uniform and bool(ys.access_const[pi])
                    else:
                        row = w / s
                        if k > 1 and float(row.max() - row.min()) > 1e-12:
                            uniform = False
                    weights[:, pi] = row

        by_wrapper: dict[str, float] = {}
        if n_paths == 1:
            for pi, wrapper in enumerate(self.wrappers):
                key = wrapper.value
                by_wrapper[key] = by_wrapper.get(key, 0.0) + float(gross[0, pi])
        lsa_taken = np.zeros((n_paths, self.n_people))
        for pidx, st in enumerate(states):
            allowance = float(st.rules.lump_sum_allowance)
            if allowance > 0.0:
                lsa_taken[:, pidx] = (lsa_start[pidx] - st.lsa) / allowance
        return WithdrawalPlan(
            lsa_taken=lsa_taken,
            gross=gross,
            weights=weights,
            pension_tax=pension_tax,
            cgt=cgt,
            unfunded=unfunded,
            surplus_month=np.zeros(k),
            surplus_pot=None,
            uniform_weights=uniform,
            draw_by_wrapper=by_wrapper,
            spending_total=spend_total,
            outflow_total=float(ys.outflow.sum()),
            contributions_total=float(ys.contrib.sum()),
            inflows_total=float(ys.inflow.sum()),
        )
