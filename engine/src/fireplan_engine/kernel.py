"""Compiled simulation kernel (Numba): every path, year and month in one parallel loop.

It implements exactly the rules of the reference implementation in `simulate.py` /
`plan.py` (ADR 0007), as scalar code per path:

- the yearly withdrawal plan (`WithdrawalPlanner.plan_year`): pension fills to the personal
  allowance and the basic-rate band, GIA with CGT, then cash, ISA, LISA and remaining pension,
  each capped by the pot's accessible year-start value; UFPLS tax-free cash within the lifetime
  lump sum allowance;
- the monthly loop: growth, need-weighted withdrawals, intra-year deficits covered from other
  accessible pots, contributions and one-off inflows, legacy-floor checks;
- survivor pot transfers and upfront tax-free cash.

Everything the kernel needs is packed into flat arrays by `simulate.KernelData`. The Python
implementation stays as the reference (and for income tables); tests check they agree.
"""

from __future__ import annotations

import numpy as np
from numba import njit, prange

EPS = 1e-9


@njit(cache=True, nogil=True)
def _tax(x: float, t: np.ndarray, r: np.ndarray, cum: np.ndarray, nb: int) -> float:
    """Piecewise-linear tax on gross income `x` (see `Schedule`)."""
    if x <= t[0]:
        return 0.0
    i = nb - 1
    while i > 0 and t[i] >= x:
        i -= 1
    return float(cum[i] + r[i] * (x - t[i]))


@njit(cache=True, nogil=True)
def _invert(
    rhs: float, scale: float, t: np.ndarray, r: np.ndarray, cum: np.ndarray, nb: int
) -> float:
    """Solve `x / scale - tax(x) = rhs` (see `Schedule.invert_affine`)."""
    inv = 1.0 / scale
    k = 0
    for i in range(nb):
        if t[i] * inv - cum[i] <= rhs:
            k = i
        else:
            break
    vk = t[k] * inv - cum[k]
    return float(t[k] + (rhs - vk) / (inv - r[k]))


@njit(cache=True, nogil=True)
def _pension_take(
    pi: int,
    pidx: int,
    target: float,
    cap: float,
    gross: np.ndarray,
    base_income: float,
    taxp: np.ndarray,
    lsa: np.ndarray,
    t: np.ndarray,
    r: np.ndarray,
    cum: np.ndarray,
    nb: int,
    f: float,
    inv_taxable: float,
) -> float:
    """Draw up to `target` net from pension pot `pi` (gross capped by `cap`); returns net."""
    base = base_income + taxp[pidx]
    allowance = lsa[pidx]
    want = target if target > 0.0 else 0.0
    tax_base = _tax(base, t, r, cum, nb)
    # Region A: the 25 % tax-free part stays within the remaining lump sum allowance.
    x_a = _invert(want + base * inv_taxable - tax_base, 1.0 - f, t, r, cum, nb)
    g_a = (x_a - base) * inv_taxable
    if g_a * f <= allowance + 1e-9:
        g_need = g_a
    else:
        x_b = _invert(want + base - allowance - tax_base, 1.0, t, r, cum, nb)
        g_need = x_b - base + allowance
    if g_need < 0.0:
        g_need = 0.0
    cap_pos = cap if cap > 0.0 else 0.0
    capped = g_need > cap_pos
    g = cap_pos if capped else g_need
    free = g * f
    if free > allowance:
        free = allowance
    taxable_add = g - free
    if capped:
        tax = _tax(base + taxable_add, t, r, cum, nb) - tax_base
    else:
        tax = g - want
    gross[pi] += g
    taxp[pidx] += taxable_add
    lsa[pidx] = allowance - free
    return g - tax


@njit(cache=True, nogil=True)
def _gia_take(
    pi: int,
    pidx: int,
    target_net: float,
    avail: float,
    gross: np.ndarray,
    base_income: float,
    taxp: np.ndarray,
    exempt: np.ndarray,
    cgt_used: np.ndarray,
    gain_f: float,
    low: float,
    high: float,
    band_top: float,
) -> float:
    """Sell GIA holdings for up to `target_net` after CGT; returns net."""
    target = target_net if target_net > 0.0 else 0.0
    base = base_income + taxp[pidx]
    basic_room = band_top - base - cgt_used[pidx]
    if basic_room < 0.0:
        basic_room = 0.0
    ex = exempt[pidx]
    if gain_f > 0.0:
        g0 = ex / gain_f
        g1 = (ex + basic_room) / gain_f
        net1 = g1 - low * basic_room
        if target <= g0:
            g_need = target
        elif target <= net1:
            g_need = (target - low * ex) / (1.0 - low * gain_f)
        else:
            g_need = (target - high * ex - (high - low) * basic_room) / (1.0 - high * gain_f)
        if g_need < 0.0:
            g_need = 0.0
    else:
        g_need = target
    a = avail if avail > 0.0 else 0.0
    g = g_need if g_need < a else a
    gain = g * gain_f
    taxable_gain = gain - ex
    if taxable_gain < 0.0:
        taxable_gain = 0.0
    within = taxable_gain if taxable_gain < basic_room else basic_room
    tax = low * within + high * (taxable_gain - within)
    gross[pi] += g
    rem = ex - gain
    exempt[pidx] = rem if rem > 0.0 else 0.0
    cgt_used[pidx] += within
    return float(g - tax)


@njit(cache=True, nogil=True)
def _plan_year(
    y: int,
    need: float,
    pots: np.ndarray,
    lsa_used: np.ndarray,
    gross: np.ndarray,
    avail: np.ndarray,
    taxp: np.ndarray,
    lsa: np.ndarray,
    lsa_start: np.ndarray,
    exempt: np.ndarray,
    cgt_used: np.ndarray,
    # year data
    avail_frac: np.ndarray,
    base_income: np.ndarray,
    tt: np.ndarray,
    rr: np.ndarray,
    cc: np.ndarray,
    nb: np.ndarray,
    fill: np.ndarray,
    lsa_allow: np.ndarray,
    cg_exempt: np.ndarray,
    cg_low: np.ndarray,
    cg_high: np.ndarray,
    cg_top: np.ndarray,
    # static data
    pen_of: np.ndarray,
    owner: np.ndarray,
    gain: np.ndarray,
    gia_order: np.ndarray,
    payout_order: np.ndarray,
    payout_pension: np.ndarray,
    f: float,
    inv_taxable: float,
) -> float:
    """One path's withdrawal plan for tax year `y`; fills `gross`, updates `lsa_used`.

    Returns the need no accessible pot could fund (unfunded).
    """
    n_pots = pots.shape[0]
    n_people = pen_of.shape[0]
    for p in range(n_pots):
        gross[p] = 0.0
        af = avail_frac[y, p]
        if af <= 0.0:
            avail[p] = -1.0  # not accessible this year
        else:
            v = pots[p] if pots[p] > 0.0 else 0.0
            avail[p] = v * af
    for q in range(n_people):
        u = 1.0 - lsa_used[q]
        if u < 0.0:
            u = 0.0
        elif u > 1.0:
            u = 1.0
        lsa_start[q] = lsa_allow[y, q] * u
        lsa[q] = lsa_start[q]
        taxp[q] = 0.0
        exempt[q] = cg_exempt[y, q]
        cgt_used[q] = 0.0

    remaining = need
    inv = inv_taxable
    # 1. Pension fills: personal allowance, then the top of the basic-rate band.
    for level in range(2):
        for q in range(n_people):
            pi = pen_of[q]
            if pi < 0 or avail[pi] < 0.0:
                continue
            if remaining <= EPS:
                break
            base = base_income[y, q] + taxp[q]
            target = fill[y, q, level]
            if base >= target - EPS:
                continue
            room = target - base
            if room < 0.0:
                room = 0.0
            g_room = room * inv
            if g_room * f > lsa[q]:
                g_room = room + lsa[q]
            left = avail[pi] - gross[pi]
            if left < g_room:
                g_room = left
            received = _pension_take(
                pi,
                q,
                remaining,
                g_room,
                gross,
                base_income[y, q],
                taxp,
                lsa,
                tt[y, q],
                rr[y, q],
                cc[y, q],
                nb[y, q],
                f,
                inv,
            )
            remaining -= received
            if remaining < 0.0:
                remaining = 0.0
    # 2. GIA pots, in plan order (CGT on each owner's gains).
    for gi in range(gia_order.shape[0]):
        pi = gia_order[gi]
        if avail[pi] < 0.0:
            continue
        if remaining <= EPS:
            break
        q = owner[pi]
        received = _gia_take(
            pi,
            q,
            remaining,
            avail[pi],
            gross,
            base_income[y, q],
            taxp,
            exempt,
            cgt_used,
            gain[pi],
            cg_low[y, q],
            cg_high[y, q],
            cg_top[y, q],
        )
        remaining -= received
        if remaining < 0.0:
            remaining = 0.0
    # 3. Cash, ISA, LISA, then remaining pension, pot by pot.
    for oi in range(payout_order.shape[0]):
        pi = payout_order[oi]
        if avail[pi] < 0.0:
            continue
        if remaining <= EPS:
            break
        left = avail[pi] - gross[pi]
        if payout_pension[oi]:
            q = owner[pi]
            net = _pension_take(
                pi,
                q,
                remaining,
                left,
                gross,
                base_income[y, q],
                taxp,
                lsa,
                tt[y, q],
                rr[y, q],
                cc[y, q],
                nb[y, q],
                f,
                inv,
            )
            remaining -= net
        else:
            take = remaining if remaining < left else left
            if take < 0.0:
                take = 0.0
            gross[pi] += take
            remaining -= take
        if remaining < 0.0:
            remaining = 0.0
    for q in range(n_people):
        if lsa_allow[y, q] > 0.0:
            lsa_used[q] += (lsa_start[q] - lsa[q]) / lsa_allow[y, q]
    return remaining if remaining > 0.0 else 0.0


@njit(cache=True, nogil=True)
def _cover_deficits(
    pots: np.ndarray,
    spill_idx: np.ndarray,
    spill_cost: np.ndarray,
    access_row: np.ndarray,
    tol: float,
) -> float:
    """Clears negative pots, covering them from other accessible pots (see simulate.py)."""
    deficit = 0.0
    for p in range(pots.shape[0]):
        if pots[p] < 0.0:
            deficit -= pots[p]
            pots[p] = 0.0
    for s in range(spill_idx.shape[0]):
        p = spill_idx[s]
        if not access_row[p]:
            continue
        cost = spill_cost[s]
        want = deficit * cost
        take = pots[p] if pots[p] < want else want
        pots[p] -= take
        deficit -= take / cost
        if deficit <= tol:
            break
    return deficit if deficit > 0.0 else 0.0


@njit(cache=True, nogil=True, parallel=True)
def simulate(
    growth: np.ndarray,  # (Y, n_paths_total, P) monthly growth factor per year
    path_idx: np.ndarray,  # (n,) rows of `growth` to simulate
    initial: np.ndarray,  # (P,)
    m0: np.ndarray,  # (Y,) first grid month of each tax year
    kk: np.ndarray,  # (Y,) months in each tax year
    need: np.ndarray,  # (Y,) total net need for the year (spend-dependent)
    weights: np.ndarray,  # (Y, K, P) monthly withdrawal weights per pot
    add: np.ndarray,  # (Y, K, P) contributions + one-off inflows
    access: np.ndarray,  # (Y, K, P) pot accessible in month
    avail_frac: np.ndarray,  # (Y, P)
    base_income: np.ndarray,  # (Y, N)
    tt: np.ndarray,  # (Y, N, B) income tax thresholds
    rr: np.ndarray,  # (Y, N, B) rates
    cc: np.ndarray,  # (Y, N, B) cumulative tax at thresholds
    nb: np.ndarray,  # (Y, N) bands used
    fill: np.ndarray,  # (Y, N, 2) pension fill levels
    lsa_allow: np.ndarray,  # (Y, N)
    cg_exempt: np.ndarray,  # (Y, N)
    cg_low: np.ndarray,
    cg_high: np.ndarray,
    cg_top: np.ndarray,
    pen_of: np.ndarray,  # (N,) pension pot of each person or -1
    owner: np.ndarray,  # (P,) person index
    gain: np.ndarray,  # (P,) GIA unrealised gain fraction
    gia_order: np.ndarray,
    payout_order: np.ndarray,
    payout_pension: np.ndarray,
    spill_idx: np.ndarray,
    spill_cost: np.ndarray,
    sink: int,
    death_y: int,
    tr_src: np.ndarray,
    tr_dst: np.ndarray,
    up_y: np.ndarray,
    up_person: np.ndarray,
    up_pen: np.ndarray,
    up_tgt: np.ndarray,
    f: float,
    inv_taxable: float,
    floor: float,
    tol: float,
    collect_year_end: bool,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    n = path_idx.shape[0]
    n_years = m0.shape[0]
    n_pots = initial.shape[0]
    n_people = pen_of.shape[0]
    liquid_end = np.empty(n)
    failure = np.full(n, -1, dtype=np.int64)
    shortfall = np.zeros(n)
    year_end = np.zeros((n, n_years if collect_year_end else 0))
    for i in prange(n):
        g_row = path_idx[i]
        pots = initial.copy()
        lsa_used = np.zeros(n_people)
        gross = np.empty(n_pots)
        avail = np.empty(n_pots)
        taxp = np.empty(n_people)
        lsa = np.empty(n_people)
        lsa_start = np.empty(n_people)
        exempt = np.empty(n_people)
        cgt_used = np.empty(n_people)
        fail = -1
        short = 0.0
        for y in range(n_years):
            k = kk[y]
            start = m0[y]
            if y == death_y:
                for e in range(tr_src.shape[0]):
                    pots[tr_dst[e]] += pots[tr_src[e]]
                    pots[tr_src[e]] = 0.0
            for e in range(up_y.shape[0]):
                if up_y[e] != y:
                    continue
                q = up_person[e]
                u = 1.0 - lsa_used[q]
                if u < 0.0:
                    u = 0.0
                elif u > 1.0:
                    u = 1.0
                room = lsa_allow[y, q] * u
                amt = pots[up_pen[e]] * f
                if amt > room:
                    amt = room
                pots[up_pen[e]] -= amt
                pots[up_tgt[e]] += amt
                lsa_used[q] = 1.0
            yneed = need[y]
            if yneed <= EPS:
                surplus = -yneed
                for j in range(k):
                    for p in range(n_pots):
                        pots[p] = pots[p] * growth[y, g_row, p] + add[y, j, p]
                    if surplus > EPS and sink >= 0:
                        pots[sink] += surplus / k
                    if floor > 0.0:
                        liquid = 0.0
                        for p in range(n_pots):
                            liquid += pots[p]
                        if (liquid < floor - EPS or short > tol) and fail < 0:
                            fail = start + j
            else:
                unfunded = _plan_year(
                    y,
                    yneed,
                    pots,
                    lsa_used,
                    gross,
                    avail,
                    taxp,
                    lsa,
                    lsa_start,
                    exempt,
                    cgt_used,
                    avail_frac,
                    base_income,
                    tt,
                    rr,
                    cc,
                    nb,
                    fill,
                    lsa_allow,
                    cg_exempt,
                    cg_low,
                    cg_high,
                    cg_top,
                    pen_of,
                    owner,
                    gain,
                    gia_order,
                    payout_order,
                    payout_pension,
                    f,
                    inv_taxable,
                )
                if unfunded > 0.0:
                    short += unfunded
                    if short > tol and fail < 0:
                        fail = start
                for j in range(k):
                    negative = False
                    for p in range(n_pots):
                        v = pots[p] * growth[y, g_row, p] - weights[y, j, p] * gross[p]
                        pots[p] = v
                        if v < 0.0:
                            negative = True
                    if negative:
                        short += _cover_deficits(pots, spill_idx, spill_cost, access[y, j], tol)
                        if floor <= 0.0 and short > tol and fail < 0:
                            fail = start + j
                    for p in range(n_pots):
                        pots[p] += add[y, j, p]
                    if floor > 0.0:
                        liquid = 0.0
                        for p in range(n_pots):
                            liquid += pots[p]
                        if (liquid < floor - EPS or short > tol) and fail < 0:
                            fail = start + j
            if collect_year_end:
                total = 0.0
                for p in range(n_pots):
                    total += pots[p]
                year_end[i, y] = total
        total = 0.0
        for p in range(n_pots):
            total += pots[p]
        liquid_end[i] = total
        failure[i] = fail
        shortfall[i] = short
    return liquid_end, failure, shortfall, year_end
