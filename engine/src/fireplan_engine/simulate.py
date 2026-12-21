"""Simulation: runs a plan over Monte Carlo paths or deterministically (ADR 0007)."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from fireplan_engine.calendar import Calendar
from fireplan_engine.jurisdiction.base import Jurisdiction
from fireplan_engine.jurisdiction.uk import UK
from fireplan_engine.model import Anchor, AnchorKind, PlanInput, PotWrapper, TaxFreeCash
from fireplan_engine.plan import (
    PAYOUT_WRAPPERS,
    SHORTFALL_TOL,
    StreamPlanner,
    WithdrawalPlanner,
    YearStreams,
)
from fireplan_engine.results import (
    Evaluation,
    FanChart,
    FanSeries,
    IncomeYear,
    YearPoint,
)
from fireplan_engine.returns import PathDraws, draw_paths

FloatArray = npt.NDArray[np.float64]
CASH = PotWrapper.CASH
# Pension money taken to cover an intra-year deficit is assumed taxed at the basic rate.
SPILL_PENSION_GROSS_UP = 1.0 / (1.0 - 0.20)


def _cover_deficits(
    pots: FloatArray, spill: list[tuple[int, float]], access: tuple[np.ndarray, ...], j: int
) -> FloatArray:
    """Clears negative pot balances and covers them from the household's other pots.

    The yearly plan sizes withdrawals from year-start values, so a fall in markets during the
    year can empty a pot before its last planned withdrawal. That money is then taken from
    other pots accessible in month `j` (cash, ISA, GIA, LISA, pension, grossed up for tax),
    as a person would. Returns the per-row deficit nothing could cover (the real shortfall).
    """
    deficit = -_row_sum(np.minimum(pots, 0.0))
    np.maximum(pots, 0.0, out=pots)
    for p, cost in spill:
        if not access[p][j]:
            continue
        take = np.minimum(pots[:, p], deficit * cost)
        pots[:, p] -= take
        deficit -= take / cost
        if float(deficit.max()) <= SHORTFALL_TOL:
            break
    return np.maximum(deficit, 0.0)


@dataclass(slots=True)
class _YearFactors:
    block: FloatArray  # (n_paths, n_pots) monthly growth factor for this tax year
    bpow: FloatArray  # block ** k
    geom: FloatArray  # sum_{j=0}^{k-1} block**j
    k: int


class Engine:
    """Pre-computes plan-level structure shared across evaluations."""

    def __init__(self, plan: PlanInput, jurisdiction: Jurisdiction | None = None) -> None:
        plan.validate()
        self.plan = plan
        self.jur: Jurisdiction = jurisdiction if jurisdiction is not None else UK()
        self.cal = Calendar(plan, self.jur)
        self.n_pots = len(plan.pots)
        self.class_names = list(plan.market.returns.keys())
        n_classes = len(self.class_names)
        self.alloc = np.zeros((n_classes, self.n_pots))
        for i, p in enumerate(plan.pots):
            if p.allocation:
                for cls, w in p.allocation.items():
                    self.alloc[self.class_names.index(cls), i] = w
            else:
                self.alloc[self.class_names.index("cash"), i] = 1.0
        self.initial = np.array([p.value for p in plan.pots], dtype=np.float64)
        # Pots that cover an intra-year deficit (see `_cover_deficits`), cheapest first, with
        # the gross amount needed per £1 net.
        spill_rank = {
            PotWrapper.CASH: 0,
            PotWrapper.ISA: 1,
            PotWrapper.GIA: 2,
            PotWrapper.LISA: 3,
            PotWrapper.PENSION: 4,
        }
        self.spill: list[tuple[int, float]] = [
            (i, SPILL_PENSION_GROSS_UP if p.wrapper is PotWrapper.PENSION else 1.0)
            for i, p in sorted(enumerate(plan.pots), key=lambda ip: spill_rank[ip[1].wrapper])
        ]
        fee = np.array([p.fee_rate for p in plan.pots], dtype=np.float64)
        self.fee_monthly = (1.0 - fee) ** (1.0 / 12.0)
        self.streams = StreamPlanner(plan, self.cal)
        self.withdrawals = WithdrawalPlanner(plan, self.cal)
        self.primary_idx = next(
            i for i, p in enumerate(plan.people) if p.id == plan.primary_person_id
        )
        self.n_draw_years = self.cal.tax_years[-1] - self.cal.base_tax_year + 1
        self._year_month_counts = [
            int(np.sum(self.cal.tax_year_of_month == ty)) for ty in self.cal.tax_years
        ]
        # Cache entries keep the PathDraws object alive so `id(draws)` cannot be reused.
        self._factor_cache: dict[
            tuple[int, bool, int, int], tuple[PathDraws | None, list[_YearFactors]]
        ] = {}
        # Survivor scenario: the dead person's pots move to the survivor's matching pot at the
        # first tax-year boundary after death (or to the survivor's GIA / the default sink).
        self._upfront_cache: dict[int, list[tuple[int, int, int, int]]] = {}
        # Compiled-kernel inputs (see `_run_kernel`), built lazily.
        self._kstatic: _KernelStatic | None = None
        self._kretire: dict[int, _KernelRetirement] = {}
        self._kgrowth: dict[tuple[int, bool, int], tuple[PathDraws | None, FloatArray]] = {}
        self.death_month: int | None = None
        self.pot_transfer: list[tuple[int, int]] = []
        if plan.survivor is not None:
            from fireplan_engine.calendar import add_months as _am

            dead_id = plan.survivor.person_id
            survivor_id = next(p.id for p in plan.people if p.id != dead_id)
            dead_birth = self.cal.people[dead_id].birth_date
            self.death_month = self.cal.month_of(
                _am(dead_birth, round(plan.survivor.death_age_years * 12))
            )
            survivor_pots = {
                p.wrapper: i for i, p in enumerate(plan.pots) if p.owner_id == survivor_id
            }
            sink = self.withdrawals.sink
            for i, p in enumerate(plan.pots):
                if p.owner_id != dead_id:
                    continue
                target = survivor_pots.get(p.wrapper)
                if target is None and sink is not None and sink != i:
                    target = sink
                if target is not None and target != i:
                    self.pot_transfer.append((i, target))

    def upfront_schedule(self, retirement_month: int) -> list[tuple[int, int, int, int]]:
        """Upfront tax-free cash events: (person, pension pot, target pot, tax-year start month).

        With `TaxFreeCash.UPFRONT`, each person takes the tax-free share of their pension
        (capped by the remaining lump sum allowance) at the start of the tax year they retire
        in, or at the first tax-year start after pension access if that is later. It moves to
        their cash pot (else their GIA, else the household sink); later pension withdrawals are
        fully taxable.
        """
        if self.plan.settings.tax_free_cash != TaxFreeCash.UPFRONT:
            return []
        cached = self._upfront_cache.get(retirement_month)
        if cached is not None:
            return cached
        out: list[tuple[int, int, int, int]] = []
        wd = self.withdrawals
        starts = sorted(self.cal.first_month_of_year.values())
        for pidx, person in enumerate(self.plan.people):
            pen = wd.pension_pot_of[pidx]
            if pen is None:
                continue
            target = None
            for want in (PotWrapper.CASH, PotWrapper.GIA):
                target = next(
                    (
                        i
                        for i, p in enumerate(self.plan.pots)
                        if p.owner_id == person.id and p.wrapper == want
                    ),
                    None,
                )
                if target is not None:
                    break
            if target is None:
                target = wd.sink
            if target is None:
                continue
            ret = self.cal.resolve_anchor(
                Anchor(AnchorKind.RETIREMENT, person_id=person.id), 0, retirement_month
            )
            access = self.streams.access_month[pen] or 0
            # The start of the tax year the person retires in (so the whole retirement year is
            # planned without UFPLS), unless the pension isn't accessible yet by then.
            year_start = int(self.cal.first_month_of_year[int(self.cal.tax_year_of_month[ret])])
            month = year_start if year_start >= access else None
            if month is None:
                due = max(ret, access)
                month = next((s for s in starts if s >= due), None)
            if month is not None:
                out.append((pidx, pen, target, month))
        self._upfront_cache[retirement_month] = out
        return out

    def draws(self, n_paths: int) -> PathDraws:
        return draw_paths(self.plan.market, self.n_draw_years, n_paths, self.plan.settings.seed)

    def year_factor_blocks(
        self,
        retirement_month: int,
        draws: PathDraws | None,
        deterministic: bool,
        n_paths: int,
    ) -> list[_YearFactors]:
        """Per-tax-year monthly growth factors plus cached power/geometric sum."""
        key = (
            retirement_month if self.plan.glide_path is not None else -1,
            deterministic,
            n_paths,
            id(draws),
        )
        entry = self._factor_cache.get(key)
        if entry is None:
            blocks = [
                self._year_factors(ty, k, retirement_month, draws, deterministic, n_paths)
                for ty, k in zip(self.cal.tax_years, self._year_month_counts, strict=True)
            ]
            self._factor_cache[key] = (draws, blocks)
            return blocks
        return entry[1]

    def _weights_for_year(self, ty: int, retirement_month: int) -> FloatArray:
        """(n_classes, n_pots) asset weights for tax year `ty` incl. glide path."""
        gp = self.plan.glide_path
        if gp is None:
            return self.alloc
        m0 = self.cal.first_month_of_year[ty]
        rel_years = (m0 - retirement_month) / 12.0
        span = gp.end_years_from_retirement - gp.start_years_from_retirement
        t = 1.0 if span <= 0 else (rel_years - gp.start_years_from_retirement) / span
        t = min(1.0, max(0.0, t))
        end = np.zeros_like(self.alloc)
        for cls, w in gp.target.items():
            end[self.class_names.index(cls), :] = w
        for i, p in enumerate(self.plan.pots):
            if p.wrapper == CASH:
                end[:, i] = self.alloc[:, i]
        return self.alloc + t * (end - self.alloc)

    def year_factors(
        self,
        ty: int,
        retirement_month: int,
        draws: PathDraws | None,
        deterministic: bool,
        n_paths: int,
    ) -> FloatArray:
        """(n_paths, n_pots) monthly growth factor for months of tax year `ty`."""
        weights = self._weights_for_year(ty, retirement_month)
        if deterministic:
            geo = np.array([self.plan.market.returns[c].geometric for c in self.class_names])
            port = weights.T @ geo  # (n_pots,)
            growth = np.clip(1.0 + port, 0.0, None) ** (1.0 / 12.0) * self.fee_monthly
            return np.broadcast_to(growth[None, :], (1, self.n_pots)).copy()
        assert draws is not None
        y = min(draws.n_years - 1, max(0, ty - self.cal.base_tax_year))
        r = draws.simple_returns()[y]  # (n_classes, n_paths)
        port = weights.T @ r  # (n_pots, n_paths)
        growth = np.clip(1.0 + port, 0.0, None) ** (1.0 / 12.0) * self.fee_monthly[:, None]
        return np.ascontiguousarray(growth.T)  # (n_paths, n_pots)

    def _year_factors(
        self,
        ty: int,
        k: int,
        retirement_month: int,
        draws: PathDraws | None,
        deterministic: bool,
        n_paths: int,
    ) -> _YearFactors:
        block = self.year_factors(ty, retirement_month, draws, deterministic, n_paths)
        bpow, geom = _pow_geom(block, k)
        return _YearFactors(block=block, bpow=bpow, geom=geom, k=k)


def _pow_geom(block: FloatArray, k: int) -> tuple[FloatArray, FloatArray]:
    """Integer power and geometric sum via multiplication (avoids slow ufunc `power`)."""
    if k <= 0:
        return np.ones_like(block), np.zeros_like(block)
    if k == 1:
        return block, np.ones_like(block)
    # Exponentiation by squaring; k <= 12 for tax-year month counts.
    result: FloatArray | None = None
    base = block
    n = k
    while n:
        if n & 1:
            result = base if result is None else result * base
        n >>= 1
        if n:
            base = base * base
    assert result is not None
    bpow = result
    denom = block - 1.0
    near = np.abs(denom) < 1e-9
    safe = np.where(near, 1.0, denom)
    geom = np.where(near, float(k), (bpow - 1.0) / safe)
    return bpow, geom


@dataclass(slots=True)
class RunResult:
    liquid_end: FloatArray  # (n_paths,)
    failure_month: npt.NDArray[np.int64]  # (n_paths,) -1 if none
    year_end: list[tuple[int, FloatArray]]  # (tax_year, liquid per path)
    income: tuple[IncomeYear, ...]
    shortfall: FloatArray  # (n_paths,) total unfunded need over the run (0 if none)


def _row_sum(a: FloatArray) -> FloatArray:
    """Sum over pots (axis 1) without numpy's slow small-axis reduction."""
    n = a.shape[1]
    if n == 0:
        return np.zeros(a.shape[0])
    if n == 1:
        return a[:, 0].copy()
    out = a[:, 0].copy()
    for i in range(1, n):
        out += a[:, i]
    return out


def _required_ratio_uniform(b: FloatArray, k: int) -> FloatArray:
    """Initial-pot multiple needed so a constant-weight withdrawal never dips below 0.

    Withdrawal happens after growth each month: x_j = pot*b**j - sum_{m<j} s_m*b**(j-1-m).
    """
    if k <= 0:
        return np.zeros_like(b)
    near = np.abs(b - 1.0) < 1e-8
    safe_b = np.where(b > 0.0, b, 1.0)
    inv_safe = 1.0 / safe_b
    binvk = np.power(inv_safe, float(k))
    denom = float(k) * (b - 1.0)
    safe_denom = np.where(near, 1.0, denom)
    r = np.where(near, 1.0, (1.0 - binvk) / safe_denom)
    return np.where(b > 0.0, r, np.inf)


def _required_ratio_row(b: FloatArray, row: FloatArray) -> FloatArray:
    """General-weight version of `_required_ratio_uniform` for one pot."""
    k = len(row)
    if k <= 0:
        return np.zeros_like(b)
    safe_b = np.where(b > 0.0, b, 1.0)
    inv_b = 1.0 / safe_b
    term = inv_b.copy()
    acc = float(row[0]) * term
    for j in range(1, k):
        term *= inv_b
        acc += float(row[j]) * term
    return np.where(b > 0.0, acc, np.inf)


def _subset_yf(yf: _YearFactors, idx: npt.NDArray[np.int64]) -> _YearFactors:
    return _YearFactors(block=yf.block[idx], bpow=yf.bpow[idx], geom=yf.geom[idx], k=yf.k)


def _run_split(
    engine: Engine,
    draws: PathDraws | None,
    retirement_month: int,
    monthly_spend: float,
    *,
    deterministic: bool,
    essentials_only: bool,
    collect_year_end: bool,
    path_indices: npt.NDArray[np.int64] | None = None,
) -> RunResult:
    """Fast path for `legacy_floor == 0`: fully funded paths skip the vectorised planner.

    Paths that can pay the scalar (unlimited-pot) yearly plan and never dip below zero follow
    a closed-form monthly update; any path that cannot is moved to the vectorised fallback
    group and keeps using `WithdrawalPlanner.plan_year` + the monthly clamp loop.
    """
    cal = engine.cal
    if path_indices is not None and not deterministic:
        n_paths = len(path_indices)
        full_blocks = engine.year_factor_blocks(
            retirement_month, draws, False, draws.n_paths if draws is not None else 1
        )
        blocks = [_subset_yf(yf, path_indices) for yf in full_blocks]
    else:
        n_paths = 1 if deterministic else (draws.n_paths if draws is not None else 1)
        blocks = engine.year_factor_blocks(retirement_month, draws, deterministic, n_paths)
    n_pots = engine.n_pots
    withdrawals = engine.withdrawals
    years = engine.streams.years(retirement_month)

    pots_s = np.tile(engine.initial, (n_paths, 1))
    idx_s = np.arange(n_paths, dtype=np.int64)
    pots_f = np.empty((0, n_pots), dtype=np.float64)
    idx_f = np.empty(0, dtype=np.int64)
    short_f = np.empty(0, dtype=np.float64)
    fail_f = np.empty(0, dtype=np.int64)
    failure = np.full(n_paths, -1, dtype=np.int64)
    year_end: list[tuple[int, FloatArray]] = []
    transferred = False
    n_people = len(engine.plan.people)
    # Share of each person's lump sum allowance used so far: identical for every S path (they
    # all followed the same scalar plans), per path in the fallback group.
    lsa_s: tuple[float, ...] = (0.0,) * n_people
    lsa_f = np.empty((0, n_people), dtype=np.float64)
    upfront = engine.upfront_schedule(retirement_month)
    free_frac = withdrawals.free_fraction

    for ty_idx, ty in enumerate(cal.tax_years):
        ys = years[ty]
        months = ys.months
        k = len(months)
        if k == 0:
            continue
        m0 = months[0]
        if (
            not transferred
            and engine.death_month is not None
            and engine.pot_transfer
            and m0 >= engine.death_month
        ):
            for src, dst in engine.pot_transfer:
                if len(pots_s):
                    pots_s[:, dst] += pots_s[:, src]
                    pots_s[:, src] = 0.0
                if len(pots_f):
                    pots_f[:, dst] += pots_f[:, src]
                    pots_f[:, src] = 0.0
            transferred = True
        for p_idx, pen, tgt, month in upfront:
            if month != m0:
                continue
            allowance = float(ys.rules[p_idx].lump_sum_allowance)
            if len(pots_s):
                room = allowance * min(1.0, max(0.0, 1.0 - lsa_s[p_idx]))
                amt = np.minimum(pots_s[:, pen] * free_frac, room)
                pots_s[:, pen] -= amt
                pots_s[:, tgt] += amt
            if len(pots_f):
                room_f = allowance * np.clip(1.0 - lsa_f[:, p_idx], 0.0, 1.0)
                amt_f = np.minimum(pots_f[:, pen] * free_frac, room_f)
                pots_f[:, pen] -= amt_f
                pots_f[:, tgt] += amt_f
                lsa_f[:, p_idx] = 1.0
            lsa_s = tuple(1.0 if i == p_idx else u for i, u in enumerate(lsa_s))
        lsa_prev = lsa_s
        yf = blocks[ty_idx]
        block = yf.block
        total_need = ys.total_need(monthly_spend, essentials_only)

        if total_need <= 1e-9:
            # No withdrawals: growth + deterministic additions only (floor is 0).
            add = ys.add_all
            add_const = ys.add_const
            add_is_const = ys.add_is_const
            add_is_zero = ys.add_is_zero
            surplus = -total_need
            if surplus > 1e-9 and withdrawals.sink is not None:
                if add_is_const:
                    add_const = add_const.copy()
                    add_const[withdrawals.sink] += surplus / k
                    add_is_zero = False
                else:
                    add = add.copy()
                    add[:, withdrawals.sink] += surplus / k
                    add_is_const = False
                    add_is_zero = False
            for is_s, pots in ((True, pots_s), (False, pots_f)):
                if len(pots) == 0:
                    continue
                if is_s and len(idx_s) == n_paths:
                    bpow, geom, b = yf.bpow, yf.geom, block
                else:
                    ids = idx_s if is_s else idx_f
                    b = block[ids]
                    bpow, geom = _pow_geom(b, k)
                if add_is_zero:
                    np.multiply(pots, bpow, out=pots)
                    continue
                if add_is_const:
                    np.multiply(pots, bpow, out=pots)
                    pots += add_const[None, :] * geom
                else:
                    coeff = np.empty_like(pots)
                    coeff[:] = add[0]
                    for j in range(1, k):
                        np.multiply(coeff, b, out=coeff)
                        coeff += add[j]
                    np.multiply(pots, bpow, out=pots)
                    pots += coeff
            if collect_year_end:
                liq = np.empty(n_paths)
                if len(pots_s):
                    liq[idx_s] = _row_sum(pots_s)
                if len(pots_f):
                    liq[idx_f] = _row_sum(pots_f)
                year_end.append((ty, liq))
            continue

        moved_pots: FloatArray | None = None
        moved_idx: npt.NDArray[np.int64] | None = None
        if len(pots_s):
            sp = withdrawals.scalar_plan(ys, monthly_spend, essentials_only, lsa_s)
            lsa_s = tuple(u + t for u, t in zip(lsa_s, sp.lsa_taken, strict=True))
            if sp.unfunded > SHORTFALL_TOL or not sp.weights:
                moved_pots = pots_s
                moved_idx = idx_s
                pots_s = np.empty((0, n_pots), dtype=np.float64)
                idx_s = np.empty(0, dtype=np.int64)
            else:
                block_s = block if len(pots_s) == n_paths and len(idx_f) == 0 else block[idx_s]
                af = ys.avail_frac
                ok = np.ones(len(pots_s), dtype=bool)
                for p, g in ((p, float(sp.gross[p])) for p in sp.weights):
                    b = block_s[:, p]
                    if sp.uniform_rows:
                        r = _required_ratio_uniform(b, k)
                    else:
                        r = _required_ratio_row(b, sp.weights[p])
                    fac = np.maximum(r, 1.0 / float(af[p]))
                    ok &= pots_s[:, p] >= g * fac * (1.0 + 1e-12) + 1e-9
                    if not ok.any():
                        break
                if not ok.any():
                    moved_pots = pots_s
                    moved_idx = idx_s
                    pots_s = np.empty((0, n_pots), dtype=np.float64)
                    idx_s = np.empty(0, dtype=np.int64)
                else:
                    if not ok.all():
                        moved_pots = pots_s[~ok]
                        moved_idx = idx_s[~ok]
                        pots_s = pots_s[ok]
                        idx_s = idx_s[ok]
                    if len(pots_s):
                        if len(idx_s) == n_paths:
                            block_s, bpow, geom = block, yf.bpow, yf.geom
                        else:
                            block_s = block[idx_s]
                            bpow, geom = _pow_geom(block_s, k)
                        old_s = pots_s
                        new_s = old_s * bpow
                        add_const = ys.add_const
                        add_is_const = ys.add_is_const
                        add_is_zero = ys.add_is_zero
                        used = [(p, float(sp.gross[p])) for p in sp.weights]
                        if sp.uniform_rows and add_is_const:
                            delta = add_const.copy()
                            for p, g in used:
                                delta[p] -= float(sp.weights[p][0]) * g
                            new_s += delta[None, :] * geom
                        else:
                            if add_is_zero:
                                delta = np.zeros((k, n_pots), dtype=np.float64)
                            elif add_is_const:
                                delta = np.broadcast_to(add_const, (k, n_pots)).astype(np.float64)
                            else:
                                delta = ys.add_all.astype(np.float64, copy=True)
                            for p, g in used:
                                wrow = sp.weights[p]
                                if sp.uniform_rows:
                                    delta[:, p] -= float(wrow[0]) * g
                                else:
                                    delta[:, p] -= wrow * g
                            if k == 1:
                                new_s += delta[0][None, :]
                            else:
                                coeff = np.empty_like(new_s)
                                coeff[:] = delta[0]
                                for j in range(1, k):
                                    np.multiply(coeff, block_s, out=coeff)
                                    coeff += delta[j]
                                new_s += coeff
                        bad = new_s[:, 0] < 0.0
                        for p in range(1, n_pots):
                            bad |= new_s[:, p] < 0.0
                        if bad.any():
                            extra_pots = old_s[bad]
                            extra_idx = idx_s[bad]
                            new_s = new_s[~bad]
                            idx_s = idx_s[~bad]
                            if moved_pots is None:
                                moved_pots = extra_pots
                                moved_idx = extra_idx
                            else:
                                moved_pots = np.concatenate([moved_pots, extra_pots])
                                moved_idx = np.concatenate([moved_idx, extra_idx])
                        pots_s = new_s
                        if len(pots_s) == 0:
                            idx_s = np.empty(0, dtype=np.int64)
        # Move any S failures into the fallback group before planning F.
        if moved_pots is not None and len(moved_pots):
            n_moved = len(moved_pots)
            assert moved_idx is not None
            moved_lsa = np.tile(np.asarray(lsa_prev, dtype=np.float64), (n_moved, 1))
            if len(pots_f):
                pots_f = np.concatenate([pots_f, moved_pots], axis=0)
                idx_f = np.concatenate([idx_f, moved_idx])
                short_f = np.concatenate([short_f, np.zeros(n_moved)])
                fail_f = np.concatenate([fail_f, np.full(n_moved, -1, dtype=np.int64)])
                lsa_f = np.concatenate([lsa_f, moved_lsa], axis=0)
            else:
                pots_f = moved_pots.copy()
                idx_f = moved_idx
                short_f = np.zeros(n_moved)
                fail_f = np.full(n_moved, -1, dtype=np.int64)
                lsa_f = moved_lsa

        if len(pots_f):
            block_f = block[idx_f]
            wp = withdrawals.plan_year(ys, pots_f, monthly_spend, essentials_only, lsa_f)
            lsa_f += wp.lsa_taken
            gross = wp.gross
            weights = wp.weights
            has_withdrawals = bool(gross.any())
            unfunded = wp.unfunded
            if bool(unfunded.any()):
                short_f += unfunded
                new_fail = (short_f > SHORTFALL_TOL) & (fail_f < 0)
                if new_fail.any():
                    fail_f[new_fail] = m0
            add_rows = ys.add_rows
            if not has_withdrawals:
                for j in range(k):
                    np.multiply(pots_f, block_f, out=pots_f)
                    if add_rows[j]:
                        pots_f += ys.add_all[j]
            else:
                step: FloatArray | None = None
                steps: FloatArray | None = None
                if wp.uniform_weights:
                    step = weights[0][None, :] * gross
                else:
                    steps = weights[:, None, :] * gross[None, :, :]
                for j, m in enumerate(months):
                    np.multiply(pots_f, block_f, out=pots_f)
                    if step is not None:
                        np.subtract(pots_f, step, out=pots_f)
                    else:
                        assert steps is not None
                        np.subtract(pots_f, steps[j], out=pots_f)
                    if float(pots_f.min()) < 0.0:
                        short_f += _cover_deficits(pots_f, engine.spill, ys.access, j)
                        new_fail = (short_f > SHORTFALL_TOL) & (fail_f < 0)
                        if new_fail.any():
                            fail_f[new_fail] = m
                    if add_rows[j]:
                        pots_f += ys.add_all[j]

        if collect_year_end:
            liq = np.empty(n_paths)
            if len(pots_s):
                liq[idx_s] = _row_sum(pots_s)
            if len(pots_f):
                liq[idx_f] = _row_sum(pots_f)
            year_end.append((ty, liq))

    liquid_end = np.empty(n_paths)
    shortfall = np.zeros(n_paths)
    if len(pots_s):
        liquid_end[idx_s] = _row_sum(pots_s)
    if len(pots_f):
        liquid_end[idx_f] = _row_sum(pots_f)
        failure[idx_f] = fail_f
        shortfall[idx_f] = short_f
    return RunResult(
        liquid_end=liquid_end,
        failure_month=failure,
        year_end=year_end,
        income=(),
        shortfall=shortfall,
    )


# --- compiled kernel glue -------------------------------------------------------------------

# Runs without an income table go through the compiled kernel (`kernel.py`). The NumPy
# implementations below stay as the reference; tests switch this off to compare the two.
USE_KERNEL = True
# Numba's default threading layer must not be entered from two threads at once, and one call
# already uses every core, so concurrent solves take turns per run.
_KERNEL_LOCK = threading.Lock()
_GROWTH_CACHE_SIZE = 6


@dataclass(slots=True)
class _KernelStatic:
    """Plan structure that depends on neither the retirement month nor the spend."""

    m0: npt.NDArray[np.int64]
    kk: npt.NDArray[np.int64]
    avail_frac: FloatArray
    access: npt.NDArray[np.bool_]
    access_f: list[FloatArray]  # per year: (k, pots)
    access_norm: list[FloatArray]
    uniform_row: list[npt.NDArray[np.bool_]]  # per year: (pots,) weight 1/k in uniform mode
    tt: FloatArray
    rr: FloatArray
    cc: FloatArray
    nb: npt.NDArray[np.int64]
    fill: FloatArray
    lsa_allow: FloatArray
    cg_exempt: FloatArray
    cg_low: FloatArray
    cg_high: FloatArray
    cg_top: FloatArray
    pen_of: npt.NDArray[np.int64]
    owner: npt.NDArray[np.int64]
    gain: FloatArray
    gia_order: npt.NDArray[np.int64]
    payout_order: npt.NDArray[np.int64]
    payout_pension: npt.NDArray[np.bool_]
    spill_idx: npt.NDArray[np.int64]
    spill_cost: FloatArray
    sink: int
    death_y: int
    tr_src: npt.NDArray[np.int64]
    tr_dst: npt.NDArray[np.int64]
    year_of_start: dict[int, int]


@dataclass(slots=True)
class _KernelRetirement:
    """Per-retirement-month inputs."""

    years: list[YearStreams]
    base_income: FloatArray  # (Y, people)
    add: FloatArray  # (Y, 12, pots)
    up_y: npt.NDArray[np.int64]
    up_person: npt.NDArray[np.int64]
    up_pen: npt.NDArray[np.int64]
    up_tgt: npt.NDArray[np.int64]


def _i64(values: list[int]) -> npt.NDArray[np.int64]:
    return np.asarray(values, dtype=np.int64).reshape(len(values))


def _kernel_static(engine: Engine) -> _KernelStatic:
    if engine._kstatic is not None:
        return engine._kstatic
    cal = engine.cal
    plan = engine.plan
    wd = engine.withdrawals
    n_y = len(cal.tax_years)
    n_p = engine.n_pots
    n_n = len(plan.people)
    statics = [engine.streams._static[ty] for ty in cal.tax_years]
    n_b = max(len(r.income_tax.t) for st in statics for r in st.rules)
    m0 = np.zeros(n_y, dtype=np.int64)
    kk = np.zeros(n_y, dtype=np.int64)
    avail_frac = np.zeros((n_y, n_p))
    access = np.zeros((n_y, 12, n_p), dtype=np.bool_)
    tt = np.zeros((n_y, n_n, n_b))
    rr = np.zeros((n_y, n_n, n_b))
    cc = np.zeros((n_y, n_n, n_b))
    nb = np.zeros((n_y, n_n), dtype=np.int64)
    fill = np.zeros((n_y, n_n, 2))
    lsa_allow = np.zeros((n_y, n_n))
    cg_exempt = np.zeros((n_y, n_n))
    cg_low = np.zeros((n_y, n_n))
    cg_high = np.zeros((n_y, n_n))
    cg_top = np.zeros((n_y, n_n))
    access_f: list[FloatArray] = []
    access_norm: list[FloatArray] = []
    uniform_row: list[npt.NDArray[np.bool_]] = []
    for y, st in enumerate(statics):
        k = len(st.months)
        if k > 12:
            raise ValueError("a tax year has more than 12 grid months")
        m0[y] = st.months[0]
        kk[y] = k
        avail_frac[y] = st.avail_frac
        for p in range(n_p):
            access[y, :k, p] = st.access[p]
        access_f.append(np.stack(st.access_float, axis=1) if n_p else np.zeros((k, 0)))
        access_norm.append(np.stack(st.access_norm, axis=1) if n_p else np.zeros((k, 0)))
        uniform_row.append(
            np.array(
                [st.access_const[p] and float(st.avail_frac[p]) > 0.0 for p in range(n_p)],
                dtype=np.bool_,
            )
        )
        for q, rules in enumerate(st.rules):
            sched = rules.income_tax
            n = len(sched.t)
            tt[y, q, :n] = sched.t
            rr[y, q, :n] = sched.r
            cc[y, q, :n] = sched.cum
            nb[y, q] = n
            levels = rules.pension_fill_levels
            fill[y, q, 0] = levels[0]
            fill[y, q, 1] = levels[1] if len(levels) > 1 else levels[0]
            lsa_allow[y, q] = rules.lump_sum_allowance
            cg = rules.capital_gains
            cg_exempt[y, q] = cg.annual_exempt
            cg_low[y, q] = cg.lower_rate
            cg_high[y, q] = cg.higher_rate
            cg_top[y, q] = cg.basic_band_top
    payout: list[int] = []
    payout_pen: list[bool] = []
    for w in PAYOUT_WRAPPERS:
        for pi in wd.pots_by_wrapper[w]:
            payout.append(pi)
            payout_pen.append(w == PotWrapper.PENSION)
    death_y = -1
    if engine.death_month is not None and engine.pot_transfer:
        death_y = next((y for y in range(n_y) if int(m0[y]) >= engine.death_month), -1)
    out = _KernelStatic(
        m0=m0,
        kk=kk,
        avail_frac=avail_frac,
        access=access,
        access_f=access_f,
        access_norm=access_norm,
        uniform_row=uniform_row,
        tt=tt,
        rr=rr,
        cc=cc,
        nb=nb,
        fill=fill,
        lsa_allow=lsa_allow,
        cg_exempt=cg_exempt,
        cg_low=cg_low,
        cg_high=cg_high,
        cg_top=cg_top,
        pen_of=_i64([-1 if p is None else p for p in wd.pension_pot_of]),
        owner=_i64(list(wd.owner_idx)),
        gain=np.asarray(wd.gain, dtype=np.float64).reshape(n_p),
        gia_order=_i64(list(wd.gia_pots)),
        payout_order=_i64(payout),
        payout_pension=np.asarray(payout_pen, dtype=np.bool_).reshape(len(payout_pen)),
        spill_idx=_i64([p for p, _c in engine.spill]),
        spill_cost=np.asarray([c for _p, c in engine.spill], dtype=np.float64).reshape(
            len(engine.spill)
        ),
        sink=-1 if wd.sink is None else wd.sink,
        death_y=death_y,
        tr_src=_i64([s for s, _d in engine.pot_transfer]),
        tr_dst=_i64([d for _s, d in engine.pot_transfer]),
        year_of_start={int(m0[y]): y for y in range(n_y)},
    )
    engine._kstatic = out
    return out


def _kernel_retirement(engine: Engine, ks: _KernelStatic, rm: int) -> _KernelRetirement:
    cache = engine._kretire
    hit = cache.get(rm)
    if hit is not None:
        return hit
    cal = engine.cal
    by_ty = engine.streams.years(rm)
    years = [by_ty[ty] for ty in cal.tax_years]
    n_y = len(years)
    base_income = np.zeros((n_y, len(engine.plan.people)))
    add = np.zeros((n_y, 12, engine.n_pots))
    for y, ys in enumerate(years):
        base_income[y] = ys.income_totals
        add[y, : len(ys.months)] = ys.add_all
    events = [
        (ks.year_of_start[month], pidx, pen, tgt)
        for pidx, pen, tgt, month in engine.upfront_schedule(rm)
        if month in ks.year_of_start
    ]
    out = _KernelRetirement(
        years=years,
        base_income=base_income,
        add=add,
        up_y=_i64([e[0] for e in events]),
        up_person=_i64([e[1] for e in events]),
        up_pen=_i64([e[2] for e in events]),
        up_tgt=_i64([e[3] for e in events]),
    )
    if len(cache) > 256:
        cache.clear()
    cache[rm] = out
    return out


def _kernel_spend(
    ks: _KernelStatic, kr: _KernelRetirement, spend: float, essentials_only: bool, n_pots: int
) -> tuple[FloatArray, FloatArray]:
    """Yearly net need and monthly withdrawal weights (as in `WithdrawalPlanner.plan_year`)."""
    n_y = len(kr.years)
    need = np.zeros(n_y)
    weights = np.zeros((n_y, 12, n_pots))
    for y, ys in enumerate(kr.years):
        total = ys.total_need(spend, essentials_only)
        need[y] = total
        if total <= 1e-9:
            continue
        k = len(ys.months)
        uniform_mode = ys.uniform_need_essential if essentials_only else ys.uniform_need
        need_w: FloatArray | None = None
        if not uniform_mode:
            spend_month = (
                ys.retired_float * ys.essential_monthly
                if essentials_only
                else ys.spend_ratio * spend
            )
            nw = np.maximum(spend_month + ys.need_other, 0.0)
            if float(nw.sum()) > 0.0:
                need_w = nw
        norm = ks.access_norm[y]
        if need_w is None:
            w = np.where(ks.uniform_row[y][None, :], 1.0 / k, norm)
        else:
            raw = need_w[:, None] * ks.access_f[y]
            s = raw.sum(axis=0)
            w = np.where(s[None, :] > 0.0, raw / np.where(s > 0.0, s, 1.0)[None, :], norm)
        weights[y, :k] = w
    return need, weights


def _kernel_growth(
    engine: Engine, rm: int, draws: PathDraws | None, deterministic: bool
) -> FloatArray:
    """(Y, paths, pots) monthly growth factors, cached like `year_factor_blocks`."""
    cache = engine._kgrowth
    key = (rm if engine.plan.glide_path is not None else -1, deterministic, id(draws))
    hit = cache.get(key)
    if hit is not None:
        return hit[1]
    n_paths = 1 if deterministic or draws is None else draws.n_paths
    growth = np.stack(
        [engine.year_factors(ty, rm, draws, deterministic, n_paths) for ty in engine.cal.tax_years]
    )
    growth = np.ascontiguousarray(growth)
    if len(cache) >= _GROWTH_CACHE_SIZE:
        cache.pop(next(iter(cache)))
    cache[key] = (draws, growth)
    return growth


def _run_kernel(
    engine: Engine,
    draws: PathDraws | None,
    retirement_month: int,
    monthly_spend: float,
    *,
    deterministic: bool,
    essentials_only: bool,
    collect_year_end: bool,
    path_indices: npt.NDArray[np.int64] | None,
) -> RunResult:
    from fireplan_engine import kernel

    ks = _kernel_static(engine)
    kr = _kernel_retirement(engine, ks, retirement_month)
    need, weights = _kernel_spend(ks, kr, monthly_spend, essentials_only, engine.n_pots)
    growth = _kernel_growth(engine, retirement_month, draws, deterministic)
    if deterministic or path_indices is None:
        idx = np.arange(growth.shape[1], dtype=np.int64)
    else:
        idx = np.ascontiguousarray(path_indices, dtype=np.int64)
    wd = engine.withdrawals
    with _KERNEL_LOCK:
        liquid_end, failure, shortfall, year_end = kernel.simulate(
            growth,
            idx,
            engine.initial,
            ks.m0,
            ks.kk,
            need,
            weights,
            kr.add,
            ks.access,
            ks.avail_frac,
            kr.base_income,
            ks.tt,
            ks.rr,
            ks.cc,
            ks.nb,
            ks.fill,
            ks.lsa_allow,
            ks.cg_exempt,
            ks.cg_low,
            ks.cg_high,
            ks.cg_top,
            ks.pen_of,
            ks.owner,
            ks.gain,
            ks.gia_order,
            ks.payout_order,
            ks.payout_pension,
            ks.spill_idx,
            ks.spill_cost,
            ks.sink,
            ks.death_y,
            ks.tr_src,
            ks.tr_dst,
            kr.up_y,
            kr.up_person,
            kr.up_pen,
            kr.up_tgt,
            wd.free_fraction,
            wd.inv_taxable,
            float(engine.plan.settings.legacy_floor),
            SHORTFALL_TOL,
            collect_year_end,
        )
    ye: list[tuple[int, FloatArray]] = (
        [(ty, year_end[:, y].copy()) for y, ty in enumerate(engine.cal.tax_years)]
        if collect_year_end
        else []
    )
    return RunResult(
        liquid_end=liquid_end,
        failure_month=failure,
        year_end=ye,
        income=(),
        shortfall=shortfall,
    )


_warm_lock = threading.Lock()
_warmed = False


def warm_up() -> None:
    """Compile the kernel, or load it from Numba's on-disk cache, using a tiny plan.

    The first compile takes ~15-20 s; with a populated cache it takes about a second. Servers
    call this at start-up (in a thread) so the first real solve doesn't wait. Idempotent.
    """
    global _warmed
    with _warm_lock:
        if _warmed:
            return
        from datetime import date

        from fireplan_engine.model import Person, PlanSettings, Pot, SpendingProfile
        from fireplan_engine.presets import build_market

        alloc = {"global_equity": 1.0}
        plan = PlanInput(
            start=date(2027, 1, 1),
            people=(Person("a", date(1960, 1, 1)),),
            primary_person_id="a",
            pots=(
                Pot("a:pension", "a", PotWrapper.PENSION, 100_000.0, alloc),
                Pot("a:isa", "a", PotWrapper.ISA, 50_000.0, alloc),
            ),
            streams=(),
            spending=SpendingProfile(),
            market=build_market("average"),
            settings=PlanSettings(n_paths=8, horizon_age_years=70),
        )
        engine = Engine(plan)
        draws = engine.draws(8)
        run(engine, draws, 0, 1_000.0, collect_year_end=True)
        run(engine, draws, 0, 1_000.0, collect_year_end=False, path_indices=np.arange(4))
        run(engine, None, 0, 1_000.0, deterministic=True, collect_year_end=False)
        _warmed = True


def run(
    engine: Engine,
    draws: PathDraws | None,
    retirement_month: int,
    monthly_spend: float,
    *,
    deterministic: bool = False,
    essentials_only: bool = False,
    collect_income: bool = False,
    collect_year_end: bool = True,
    path_indices: npt.NDArray[np.int64] | None = None,
) -> RunResult:
    if USE_KERNEL and not collect_income:
        return _run_kernel(
            engine,
            draws,
            retirement_month,
            monthly_spend,
            deterministic=deterministic,
            essentials_only=essentials_only,
            collect_year_end=collect_year_end,
            path_indices=path_indices,
        )
    if collect_income or engine.plan.settings.legacy_floor > 0.0:
        return _run_general(
            engine,
            draws,
            retirement_month,
            monthly_spend,
            deterministic=deterministic,
            essentials_only=essentials_only,
            collect_income=collect_income,
            collect_year_end=collect_year_end,
            path_indices=path_indices,
        )
    return _run_split(
        engine,
        draws,
        retirement_month,
        monthly_spend,
        deterministic=deterministic,
        essentials_only=essentials_only,
        collect_year_end=collect_year_end,
        path_indices=path_indices,
    )


def _run_general(
    engine: Engine,
    draws: PathDraws | None,
    retirement_month: int,
    monthly_spend: float,
    *,
    deterministic: bool = False,
    essentials_only: bool = False,
    collect_income: bool = False,
    collect_year_end: bool = True,
    path_indices: npt.NDArray[np.int64] | None = None,
) -> RunResult:
    plan = engine.plan
    cal = engine.cal
    if path_indices is not None and not deterministic:
        n_paths = len(path_indices)
        full_blocks = engine.year_factor_blocks(
            retirement_month, draws, False, draws.n_paths if draws is not None else 1
        )
        blocks = [_subset_yf(yf, path_indices) for yf in full_blocks]
    else:
        n_paths = 1 if deterministic else (draws.n_paths if draws is not None else 1)
        blocks = engine.year_factor_blocks(retirement_month, draws, deterministic, n_paths)
    pots = np.tile(engine.initial, (n_paths, 1))
    shortfall = np.zeros(n_paths)
    failure = np.full(n_paths, -1, dtype=np.int64)
    floor = plan.settings.legacy_floor
    years = engine.streams.years(retirement_month)
    year_end: list[tuple[int, FloatArray]] = []
    income_rows: list[IncomeYear] = []
    lsa_used = np.zeros((n_paths, len(plan.people)))
    upfront = engine.upfront_schedule(retirement_month)
    free_frac = engine.withdrawals.free_fraction

    transferred = False
    for ty_idx, ty in enumerate(cal.tax_years):
        ys = years[ty]
        months = ys.months
        m0 = months[0]
        if (
            not transferred
            and engine.death_month is not None
            and engine.pot_transfer
            and m0 >= engine.death_month
        ):
            for src, dst in engine.pot_transfer:
                pots[:, dst] += pots[:, src]
                pots[:, src] = 0.0
            transferred = True
        upfront_cash = 0.0
        for p_idx, pen, tgt, month in upfront:
            if month != m0:
                continue
            allowance = float(ys.rules[p_idx].lump_sum_allowance)
            room = allowance * np.clip(1.0 - lsa_used[:, p_idx], 0.0, 1.0)
            amt = np.minimum(pots[:, pen] * free_frac, room)
            pots[:, pen] -= amt
            pots[:, tgt] += amt
            lsa_used[:, p_idx] = 1.0
            upfront_cash += float(np.mean(amt))
        block = blocks[ty_idx].block
        total_need = ys.total_need(monthly_spend, essentials_only)
        add = ys.add_all
        add_rows = ys.add_rows
        step: FloatArray | None = None
        steps: FloatArray | None = None
        if total_need <= 1e-9:
            # No withdrawals this year: spending + outflows are covered by stream income.
            has_withdrawals = False
            unfunded = None
            pension_tax = None
            cgt = None
            draw_by_wrapper: dict[str, float] = {}
            spending_total = (
                ys.essential_monthly * ys.retired_count
                if essentials_only
                else monthly_spend * ys.spend_ratio_sum
            )
            surplus_total = -total_need
            if surplus_total > 1e-9 and engine.withdrawals.sink is not None:
                sink = engine.withdrawals.sink
                add = ys.add_all.copy()
                add[:, sink] += surplus_total / len(months)
                add_rows = tuple(True for _ in months)
        else:
            wp = engine.withdrawals.plan_year(ys, pots, monthly_spend, essentials_only, lsa_used)
            lsa_used += wp.lsa_taken
            if collect_income:
                for p_idx in range(len(plan.people)):
                    upfront_cash += float(np.mean(wp.lsa_taken[:, p_idx])) * float(
                        ys.rules[p_idx].lump_sum_allowance
                    )
            gross = wp.gross
            weights = wp.weights
            has_withdrawals = bool(gross.any())
            unfunded = wp.unfunded
            pension_tax = wp.pension_tax
            cgt = wp.cgt
            draw_by_wrapper = wp.draw_by_wrapper
            spending_total = wp.spending_total
            if has_withdrawals:
                if wp.uniform_weights:
                    step = weights[0][None, :] * gross
                else:
                    steps = weights[:, None, :] * gross[None, :, :]

        if total_need > 1e-9:
            assert unfunded is not None
            if bool(unfunded.any()):
                shortfall += unfunded
                if floor == 0.0:
                    new_fail = (shortfall > SHORTFALL_TOL) & (failure < 0)
                    failure[new_fail] = m0

        if not has_withdrawals:
            # Growth + contributions only; nothing can go negative or unfunded.
            if floor == 0.0:
                for k in range(len(months)):
                    np.multiply(pots, block, out=pots)
                    if add_rows[k]:
                        pots += add[k]
            else:
                for k, m in enumerate(months):
                    np.multiply(pots, block, out=pots)
                    if add_rows[k]:
                        pots += add[k]
                    liquid = _row_sum(pots)
                    new_fail = ((liquid < floor - 1e-9) | (shortfall > SHORTFALL_TOL)) & (
                        failure < 0
                    )
                    if new_fail.any():
                        failure[new_fail] = m
        elif floor == 0.0:
            for k, m in enumerate(months):
                np.multiply(pots, block, out=pots)
                if step is not None:
                    pots -= step
                else:
                    assert steps is not None
                    pots -= steps[k]
                if float(pots.min()) < 0.0:
                    shortfall += _cover_deficits(pots, engine.spill, ys.access, k)
                    new_fail = (shortfall > SHORTFALL_TOL) & (failure < 0)
                    if new_fail.any():
                        failure[new_fail] = m
                if add_rows[k]:
                    pots += add[k]
        else:
            for k, m in enumerate(months):
                np.multiply(pots, block, out=pots)
                if step is not None:
                    pots -= step
                else:
                    assert steps is not None
                    pots -= steps[k]
                if float(pots.min()) < 0.0:
                    shortfall += _cover_deficits(pots, engine.spill, ys.access, k)
                if add_rows[k]:
                    pots += add[k]
                liquid = _row_sum(pots)
                new_fail = ((liquid < floor - 1e-9) | (shortfall > SHORTFALL_TOL)) & (failure < 0)
                if new_fail.any():
                    failure[new_fail] = m
        if collect_year_end:
            liquid_end = _row_sum(pots)
            year_end.append((ty, liquid_end))
        if collect_income:
            last_m = months[-1]
            age = cal.age(plan.primary_person_id, last_m)
            tax_extra = (
                float(np.mean(pension_tax + cgt))
                if pension_tax is not None and cgt is not None
                else 0.0
            )
            income_rows.append(
                IncomeYear(
                    tax_year=ty,
                    primary_age_years=age,
                    net_stream_income=float(ys.gross_stream - ys.base_tax),
                    taxable_stream_income=float(ys.taxable_stream),
                    pension_drawdown=draw_by_wrapper.get("pension", 0.0),
                    gia_drawdown=draw_by_wrapper.get("gia", 0.0),
                    cash_drawdown=draw_by_wrapper.get("cash", 0.0),
                    isa_drawdown=draw_by_wrapper.get("isa", 0.0),
                    lisa_drawdown=draw_by_wrapper.get("lisa", 0.0),
                    contributions=float(ys.contrib.sum()),
                    one_off_inflows=float(ys.inflow.sum()),
                    spending=spending_total,
                    tax=float(ys.base_tax) + tax_extra,
                    tax_free_cash=upfront_cash,
                )
            )
        del block
    if not collect_year_end:
        liquid_end = _row_sum(pots)
    return RunResult(
        liquid_end=liquid_end,
        failure_month=failure,
        year_end=year_end,
        income=tuple(income_rows),
        shortfall=shortfall,
    )


def _fan(year_end: list[tuple[int, FloatArray]], cal: Calendar, primary_id: str) -> FanChart:
    p10: list[YearPoint] = []
    p50: list[YearPoint] = []
    p90: list[YearPoint] = []
    if not year_end:
        return FanChart(FanSeries(()), FanSeries(()), FanSeries(()))
    # One percentile call over a (years, paths) matrix instead of one per year.
    q = np.percentile(np.stack([v for _ty, v in year_end]), [10, 50, 90], axis=1)
    for i, (ty, _values) in enumerate(year_end):
        last_m = cal.month_range_of_year[ty][1] - 1
        age = cal.age(primary_id, last_m)
        p10.append(YearPoint(ty, age, float(q[0, i])))
        p50.append(YearPoint(ty, age, float(q[1, i])))
        p90.append(YearPoint(ty, age, float(q[2, i])))
    return FanChart(FanSeries(tuple(p10)), FanSeries(tuple(p50)), FanSeries(tuple(p90)))


def _depletion_ages(
    failure: npt.NDArray[np.int64], cal: Calendar, primary_id: str
) -> tuple[float, ...]:
    ages = sorted(cal.age(primary_id, int(m)) for m in failure.tolist() if int(m) >= 0)
    return tuple(ages)


def evaluate(
    engine: Engine,
    draws: PathDraws | None,
    retirement_month: int,
    monthly_spend: float,
    *,
    deterministic: bool = False,
    essentials_only: bool = False,
    include_fan: bool = False,
    include_deterministic: bool = False,
    include_income: bool = False,
) -> Evaluation:
    """Run one plan and build an `Evaluation` (headline metrics always)."""
    cal = engine.cal
    rm = max(0, min(cal.n_months - 1, int(retirement_month)))
    res = run(
        engine,
        draws,
        rm,
        monthly_spend,
        deterministic=deterministic,
        essentials_only=essentials_only,
        collect_income=include_income and deterministic,
        collect_year_end=include_fan,
    )
    # A path succeeds if it never drops below the legacy floor (the monthly check) and ends at
    # or above it.
    if engine.plan.settings.legacy_floor <= 0.0:
        ok = (res.failure_month < 0) & (res.liquid_end >= -1e-9)
    else:
        ok = res.failure_month < 0
    success = float(np.mean(ok)) if len(res.failure_month) else 0.0
    vals = res.liquid_end
    dep = _depletion_ages(res.failure_month, cal, engine.plan.primary_person_id)
    fan = _fan(res.year_end, cal, engine.plan.primary_person_id) if include_fan else None
    det_legacy = 0.0
    income: tuple[IncomeYear, ...] = ()
    if include_deterministic or include_income:
        det = run(
            engine,
            None,
            rm,
            monthly_spend,
            deterministic=True,
            collect_income=include_income,
            collect_year_end=False,
        )
        det_legacy = float(det.liquid_end[0])
        income = det.income
    return Evaluation(
        retirement_age_months=rm,
        monthly_spend=monthly_spend,
        success_rate=success,
        essentials_success_rate=float("nan"),
        mean_legacy=float(np.mean(vals)),
        median_legacy=float(np.median(vals)),
        p10_legacy=float(np.percentile(vals, 10)),
        depletion_ages=dep,
        fan=fan,
        income=income,
        deterministic_legacy=det_legacy,
        n_paths=len(vals),
    )
