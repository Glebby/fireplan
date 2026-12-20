# fireplan — v1 specification

> Working name. "FIREPlan" / "FIRE Plan" already exist as app-store apps in the same category;
> pick a distinct public name before the first public release.

fireplan is a **self-hosted, open-source** app that combines a **unified investment portfolio** across
brokers (ETFs, bonds, stocks, cash, pensions) with a **retirement planner** that reads that portfolio
and answers two questions:

1. **"What can I spend?"** — given a retirement age, what monthly spend is sustainable?
2. **"When can I retire?"** — given a monthly spend, what is the earliest sustainable retirement age?

Every decision below was agreed in a design session; the numbered log is in
[`decisions.md`](decisions.md). Bigger architectural choices have ADRs in [`adr/`](adr/).

---

## 1. Product scope

| Area | v1 |
|---|---|
| Deployment | Self-hosted, **single household** (several people). Schema carries `household_id` so multi-tenancy is possible later. |
| Jurisdiction | **UK only**, behind a `Jurisdiction` interface. |
| Licence | **AGPL-3.0-only**. Contributors sign a CLA so the project can be dual-licensed later. |
| Platforms | Expo universal app, **web-first**. Native builds are v2. |
| AI | v2 (LiteLLM, read-only tools, opt-in, local models supported). |
| Disclaimer | "Not financial advice" on first run and in the planner footer; every result shows its assumptions. |

## 2. Architecture

```
/apps/mobile          Expo Router app (web-first), NativeWind, TanStack Query
/packages/api-client  TypeScript client generated from the backend's OpenAPI schema
/backend              FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2
/engine               fireplan_engine — pure Python simulation package (no I/O)
/docker               Dockerfiles, nginx config
/docs                 spec, roadmap, decisions, ADRs, assumptions
```

- **Postgres is the only datastore.** No Redis, no Mongo. JSONB for semi-structured data,
  **Procrastinate** (Postgres-backed) for jobs, in-process LRU behind a cache interface.
- **Money:** `NUMERIC(20,6)` columns, `Decimal` in Python, **strings** in JSON. Floats only inside the engine.
- **Engine** is a standalone package: takes a fully-resolved `PlanInput`, returns results. The backend
  builds `PlanInput` from the DB. The future AI assistant calls the same function.
- **CPU-bound solves** run via `anyio.to_thread` with a concurrency limit (~2); a newer slider request
  supersedes a stale one.
- **Python tooling:** uv workspace (`backend`, `engine`). **JS tooling:** pnpm workspace.
- **API client** is generated from FastAPI's OpenAPI; CI fails if it is stale.
- **Deployment:** Docker Compose — `backend`, `worker`, `postgres`, `web` (nginx serving the static
  Expo web build and proxying `/api` to the backend, so the browser sees one origin). Images published
  to GHCR. HTTPS is the self-hoster's reverse proxy (Tailscale / Cloudflare Tunnel recommended).
- **Observability:** JSON logs (never amounts, holdings or tokens), `/healthz` + `/readyz`, optional
  Sentry DSN, job-run history visible in the UI.

## 3. Auth & security

- Generic **OIDC** (Authlib) with **Google** preconfigured; any OIDC provider works.
- `ALLOWED_EMAILS` allowlist. **First user to log in becomes household admin** and invites others by email.
- Optional **local admin password** (argon2) as a break-glass login.
- After OIDC, the app issues **its own session**: server-side session row + httpOnly, Secure,
  SameSite=Lax cookie on web; bearer token (SecureStore) for native later. Google tokens are not kept.
- Broker/LLM secrets encrypted at rest with a key derived from `FIREPLAN_SECRET_KEY`; never returned to clients.
- **Household isolation** enforced in one place — the repository layer — with cross-household read tests.
  Postgres RLS held in reserve for multi-tenant.

## 4. Portfolio

### Data model
- **Household → Person** (name, date of birth, tax region rUK/Scotland).
- **Account**: owner (person or joint), **wrapper** (ISA, SIPP, workplace DC, LISA, GIA, cash, DB pension,
  property, other), provider, currency, **tags** (many-to-many) for custom groups.
- **Instrument**: keyed by **ISIN**, per-provider symbol mappings, **asset class** (seed defaults for
  common ETFs, user-overridable; multi-asset funds split by fixed ratio), bond fields (coupon, maturity).
- **Transaction ledger** (source of truth): buy, sell, dividend, interest, fee, deposit, withdrawal,
  FX, transfer, opening position, split/consolidation. Stored in original currency.
- **Manual valuation accounts** for workplace pensions, cash, Premium Bonds, property: dated valuations,
  no transactions; step-wise between entries. Property excluded from the planner by default.
- **Defined benefit pension** is an income stream, not a pot.

### Currency & prices
- Base **GBP**, reporting currency switchable. **GBX** is its own currency code.
- Daily FX from ECB (frankfurter.app).
- Pluggable price providers: Yahoo (default), EODHD (optional key), manual prices.

### Import
- Every import is **staged → previewed → committed**. Preview shows new rows, duplicates, unmapped
  instruments, currency issues.
- Dedupe hash on (account, date, type, instrument, quantity, amount) + broker transaction ID when present.
- **Raw source kept** (`bytea`) per `import_batch` → re-parse history; one-click batch undo.
- Sources: generic CSV, **IBKR Flex Web Service** (scheduled), **AJ Bell** and **HL** CSV parsers
  (built from user-supplied scrubbed samples in `samples/`, git-ignored).
- Corporate actions v1: split/consolidation transaction, instrument rename/merge tool. ERI ignored.

### Dashboard
- Value over time (contributions vs growth), XIRR + TWR per selection.
- Allocation by asset class / wrapper / owner / provider / currency.
- Dividend + interest income (trailing 12m, by month). Merged holdings table across accounts.
- Filter by any combination of built-in groupings and tags.
- Backed by a **materialised daily valuation** table recomputed on change.
- ETF look-through (region/sector) is v2.

### Data ownership
- One-click JSON export/import of the whole household; documented `pg_dump` backup recipe.

## 5. Retirement planner

### Modes
- **Mode A — What can I spend?** Retirement age slider → sustainable monthly spend.
- **Mode B — When can I retire?** Monthly spend slider → earliest sustainable retirement age.
- Toggling carries the current solution across. Both show headline number + fan chart (real £,
  p10/p50/p90) + income-sources stacked chart (state pension, DB, drawdown by wrapper, tax).

### Definitions
- **Sustainable** = at least **N%** of Monte Carlo paths (default 90%) keep **liquid assets** ≥
  **legacy floor** (default £0 real) until the **horizon** (default age 95 of the younger person).
  Deterministic (preset-return) answer shown alongside.
- **Liquid assets** = all investment pots + cash. Home excluded; downsizing only as an explicit one-off.
- **Spend** = **net, after-tax, monthly, today's £**, grossed up through the tax model.
  The phase profile is kept as ratios; the solver scales the whole profile; headline = go-go level.
- Spending profile: **go-go / slow-go / no-go** phases (editable ages/levels, optional care bump),
  or a simple "real spend falls X%/yr" mode. **Essential vs discretionary** split; report whether
  essentials are always covered.
- Solver varies the **primary person's** retirement age (default: you). Optional "linked" retirement.
- **Before retirement:** pot growth + explicit contribution streams only. **From retirement:** all
  income streams count against spending; pots fund the shortfall.

### Inputs
- **Cash-flow streams** (one model): person · amount · start · end · real growth · taxable · frequency ·
  survivor rule. Presets: salary, state pension (SPA from DOB; forecast amount from gov.uk), DB pension,
  rental, annuity, one-offs, **contributions** into a specific pot.
- **Market presets** (cautious / average / optimistic): real return, volatility and correlations
  **per asset class**; allocation from real holdings; optional **glide path**; annual rebalancing.
- **Assumptions** (versioned config with "as of" date): CPI (default 2.5%), tax thresholds frozen
  nominally until the legislated date then CPI-linked (fiscal drag), state pension real growth
  (default 0%, triple-lock option), platform fees + OCF drag.
- **UK tax (simplified):** income tax per person (rUK/Scottish bands), personal allowance each,
  25% tax-free cash within the lump sum allowance (upfront or UFPLS), pension access age from DOB
  (55 → 57 from 6 April 2028), ISA tax-free, simplified CGT on GIA.
  **Withdrawal order heuristic:** GIA/ISA bridge until pension access → pensions to fill each person's
  personal allowance + basic-rate band → ISA.
- **Survivor scenario** (optional, default off): first death at age X for person Y, survivor spend %,
  per-stream survivor rules.

### Engine
- **Monthly** time step. Correlated **Student-t** annual draws per asset class.
- **Common random numbers** (fixed seed) across slider moves and solver iterations — no jitter.
- **Bisection** solver: ~10–12 iterations; resolution 1 month / £10.
- Target < 300 ms per solve: 2,000 paths while dragging, 10,000 on release.
- **Infeasible** → "Not achievable by 75 at 90%" + nearest alternatives + **lever sensitivities**.
- **Scenarios**: named parameter sets, run against the live portfolio (optional pinned snapshot);
  compare 2–3 overlaid.
- **Tests**: golden hand-worked scenarios, Hypothesis monotonicity properties, fixed-seed snapshots.

## 6. Frontend
- Expo Router, **NativeWind**, small in-house component set (Card, Stat, Slider, Table).
- **TanStack Query** for server data; planner slider state local (Zustand), only debounced solves hit the server.
- `seed-demo` command creates a fictional household for dev, screenshots, demo and tests.
