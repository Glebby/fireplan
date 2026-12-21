# ADR 0007 — Planner engine conventions

**Status:** accepted · 2026-12 (M3)

Implementation choices within the agreed spec (§6) and decisions 18–35, for the pure
`fireplan_engine` package (ADR 0003). Market presets and their sources are in
`docs/assumptions.md`.

## Decision

### Model
- **Everything is real** (today's pounds) and floating point inside the engine. The backend
  converts `Decimal` holdings to floats at the boundary and results back to rounded strings.
- **Pots**, not accounts: one pot per (owner, wrapper) — `pension`, `isa`, `lisa`, `gia`, `cash`.
  The backend aggregates accounts into pots; joint accounts are split equally between the two
  people. At most two people (the survivor option needs exactly two).
- **Asset classes** follow the backend `AssetClass` order. Each pot has an allocation (default
  100 % cash) and an annual fee.
- **Streams** (income, state pension, DB pension, employment, contributions, one-offs) start and
  end at anchors resolved to months: a date, an age, retirement, state pension age or pension
  access age. Contributions go to a target pot; one-off inflows go to a target pot or the
  primary's sink (GIA → ISA → cash).

### Time and returns
- **Monthly steps** on a grid from the plan start to the horizon (age 95 of the *youngest*
  person by default). Taxes are planned per **UK tax year** (6 April; the grid uses April as the
  first month).
- **Annual correlated Student-t shocks** (df 5), standardised to unit variance, drawn once per
  (correlation, df, shape, seed) and cached read-only. Each tax year uses one annual draw; the
  monthly factor is `(1 + r)^(1/12) × (1 − fee)^(1/12)` per pot, with the glide path applied per
  tax year relative to the retirement month (cash pots are never glided).
- **Deterministic projection** uses each class's geometric return.
- **Common random numbers**: every evaluation within a solve, and every solve on the same
  `PlanSolver`, uses the same draws.

### Cash flows and tax
- **Spending is drawn only from the primary's retirement month.** Before retirement the plan
  only adds contributions; pre-retirement income is assumed to fund living costs outside the plan.
- The yearly need is spending (headline × profile ratio, × survivor ratio after a death) plus
  one-off outflows plus tax on post-retirement stream income, minus that income.
- **Withdrawal order per tax year:** each person's pension fills to the personal allowance, then
  to the top of the basic-rate band (UFPLS: 25 % tax-free, limited by the lump sum allowance);
  then GIA (CGT on a fixed gain fraction from the initial value and cost basis, £3,000 exempt,
  18 %/24 % split at the basic band); then cash, ISA, LISA, and finally the remaining pension.
- **Lump sum allowance is lifetime**: the engine tracks, per path and person, the share of the
  (nominally frozen) allowance already used; its remaining real value erodes with CPI.
- **Tax-free cash**: `ufpls` (default) makes 25 % of each pension withdrawal tax-free while
  the allowance lasts. `upfront` takes 25 % of the pension (capped by the allowance) at the
  start of the tax year the person retires in (or after pension access, if later) into their
  cash pot (else GIA, else the sink); later pension withdrawals are fully taxable.
- Income streams marked **not taxable** reduce the need without income tax or NI.
- **Within a year**, each pot's planned gross withdrawal is spread over the months it is
  accessible, weighted by monthly need (weights sum to one per pot). Each draw is capped at what is
  left in the pot *at the start of the year* after earlier draws that year.
- **Intra-year deficits**: if a fall in markets empties a pot before its last planned draw of
  the year, the rest is taken from other pots accessible that month (cash, ISA, GIA, LISA, then
  pension grossed up at the 20 % basic rate), as a person would. CGT on such GIA top-ups is
  ignored (small amounts).
- **Shortfall**: need that no accessible pot can fund is added to the path's shortfall at the
  first month of the tax year, plus any intra-year deficit nothing could cover. Shortfalls under
  a penny are floating-point residue and ignored. (Both rules fixed false failures that left
  paths "failed" with tens of thousands still invested. That understated sustainable spend by
  ~20 % in one test plan and broke the per-path monotonicity the solver relies on.)

### Success and results
- A path **succeeds** if it never has a shortfall, never drops below the legacy floor and ends at
  or above it. The success rate is the share of successful paths; the target defaults to 90 %.
- Fan chart: p10/p50/p90 of liquid wealth at each tax-year end. Income rows come from the
  deterministic run at the solved plan.

### Solvers
- **Mode A** (age → spend): the largest multiple of **£10/month** that meets the target.
  **Mode B** (spend → age): the earliest **month** that meets the target, up to the maximum
  retirement age. Answers are unique on these grids, so they don't depend on search order.
- The search brackets from the previous answer on the same `PlanSolver` (warm start while a
  slider is dragged) or from £1,000 / the latest allowed age, expands geometrically, then bisects.
- **Path elimination**: once a probe is feasible, paths that failed can't succeed at harder
  settings and are dropped; once infeasible, successes are counted and dropped. Later probes only
  simulate undecided paths. This assumes each path's outcome is monotone in spend and in
  retirement month; the reported success rate is always recomputed on all paths at the answer.
- The deterministic answer uses false position on a continuous margin (end wealth above the floor
  minus shortfall), falling back to bisection where margin and success disagree.
- Infeasible answers come with lever sensitivities (Mode A: retire 1–2 years later or 1 earlier;
  Mode B: spend 10 % / 20 % less).

### Performance
- Runs go through a compiled kernel (`kernel.py`, Numba, parallel over paths): per path, the
  yearly withdrawal plan and the monthly loop run as scalar code. Python packs the plan into flat
  arrays (tax schedules padded per person and year, month weights, contributions, growth factors)
  and caches them per plan, retirement month and draws. Calls are serialised by a lock: Numba's
  default threading layer can't be entered from two threads at once, and one call already uses
  every core.
- The NumPy implementations (`_run_general`, and `_run_split` with its closed-form fast path for
  fully funded paths) stay as the reference, and still produce the deterministic income table.
  `test_kernel.py` checks the kernel against `_run_general` on a two-person plan with every
  wrapper and the survivor, upfront tax-free cash, legacy floor and glide path variants: end
  wealth agrees to within 2p per path, and a path may flip only when it sits exactly on the 1p
  shortfall tolerance (at most 1 in 300).
- Measured on the dev machine (22 cores, Python 3.13, NumPy 2.5, Numba 0.68), demo household (two
  people, seven pots): a warm 2,000-path solve while dragging takes ~0.06–0.11 s, and a 10,000-path
  solve on release ~0.18–0.30 s, including infeasible Mode B with levers (previously ~6 s). This
  meets the 300 ms target (decision 30) on this machine; a server with fewer cores will be slower
  roughly in proportion.
- The first compile takes ~15–20 s. Numba caches it on disk (`cache=True`), after which loading
  takes about a second. `warm_up()` compiles with a tiny plan; the API calls it in a background
  thread at start-up, and the backend image runs it at build time with `NUMBA_CACHE_DIR` set to a
  directory the app user can write (Numba won't import cached kernels without one).

## Consequences
- Withdrawals don't use growth within the year, so a path can show a small shortfall in its
  final, partly funded year while some growth is left. This is slightly conservative.
- Per-path monotonicity is checked by a regression test on a grid of spends (kernel and general
  routes). If a future rule breaks it, the solver could report a success rate just under target.
- Partial tax years at the start and end of the grid are planned with their own month counts.
- Fixed-seed snapshots of whole solves (`engine/tests/snapshots/solves.json`) catch unintended
  changes in answers; intended ones are regenerated and reviewed (`docs/development.md`).
- Simulation rules now live in two places: the kernel and the NumPy reference. Every rule
  change must be made in both, and `test_kernel.py` fails if they drift apart.
- Numba (and llvmlite) is an engine dependency, approved by the user; it pins the NumPy and
  Python versions we can move to.
