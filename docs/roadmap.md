# Roadmap

## v1 milestones

### M1 — Skeleton
- [x] Monorepo: uv workspace (`backend`, `engine`), pnpm workspace (`apps/mobile`, `packages/api-client`)
- [x] Docker Compose (postgres, backend, web), `.env.example`
- [x] Postgres + Alembic baseline migration
- [x] Auth: OIDC (Google preset) + `ALLOWED_EMAILS`, first user = admin, local admin password, server-side sessions
- [x] Household + people (DOB, tax region) API and screens
- [x] Repository-layer household scoping + isolation tests
- [x] Secrets encryption utility
- [x] Structured logging, `/healthz`, `/readyz`
- [x] Generated API client + staleness check
- [x] CI (lint, types, tests, client freshness, docker build)
- [x] AGPL licence, CLA note, disclaimer

### M2 — Ledger core
- [x] Accounts (owner, wrapper, provider, tags), instruments (ISIN, mappings, asset class seed list)
- [x] Transaction ledger + opening positions; manual valuation accounts
- [x] Generic CSV import: staging, preview, dedupe, raw source kept, batch undo
- [x] Procrastinate worker; price (Yahoo/EODHD/manual) + FX (ECB) jobs; job-status UI
- [x] Materialised daily valuations
- [x] `seed-demo`

Implementation decisions: `docs/adr/0006-ledger-conventions.md`. Dashboard charts are deferred
to M5 (the M2 dashboard shows figures and tables).

### M3 — Planner v1
- [x] `docs/assumptions.md` with sourced market presets — signed off 2026-12-21 (cautious
      option on every open question, §7)
- [x] `Jurisdiction` interface + UK rules (tax, PCLS/LSA, access ages, SPA, survivor rules)
- [x] Cash-flow streams + contributions
- [x] Engine: monthly MC (Student-t, correlated), deterministic, glide path, fees, rebalancing
- [x] Solvers: Mode A (spend) / Mode B (age), infeasibility + lever sensitivities, survivor option
- [x] Saved scenarios (live or frozen pots) + comparison of 2–3
- [x] Golden, property and snapshot tests (fixed-seed solves in `engine/tests/snapshots/`)
- [x] Planner API (`/api/planner/*`) with isolation tests; web planner screen, including
      glide path and the mix assumed for accounts without holdings

Implementation decisions: `docs/adr/0007-planner-engine.md`. Solves run in a compiled Numba
kernel: on the dev machine a warm 10,000-path solve takes ~0.18–0.30 s and a 2,000-path draft
~0.06–0.11 s for a two-person, seven-pot plan, within the 300 ms target. End to end, a solve
request also rebuilds the live pots from the ledger (~0.25–0.5 s on the demo), so a full answer
takes ~0.45–0.8 s to arrive; caching the pots per ledger state is the obvious next step.

### M4 — Brokers
- [x] Per-account cash tracking (trades-only exports) + "set cash balance" tool
- [x] Import format detection, ignored rows, name-keyed mappings with suggestions
- [x] AJ Bell transaction-history parser (from samples)
- [x] Import preview: account value now vs after, mapped names with "Change", price/ticker checks
- [x] AJ Bell holdings (portfolio) CSV: reconcile units and cash, create instruments from tickers
- [x] Online instrument lookup (Yahoo; EODHD first if configured): suggestions, auto-map of exact
      identifier hits, lookup-first creation, guessed asset classes, household opt-out (ADR 0009)
- [x] Providers table (replaces free-text `accounts.provider`); Settings > Providers
- [x] IBKR Flex XML upload (#12) and Flex Web Service sync, nightly and "Sync now", committed
      when every row resolves (#13); set-up in `docs/ibkr-flex-setup.md`
- [x] HL CSV parsers (from samples): transaction history and holdings
- [x] Split/consolidation tool + instrument merge (duplicates) and dated conversion (#35)

Implementation decisions: `docs/adr/0008-broker-imports-and-cash-tracking.md` and
`docs/adr/0009-instrument-lookup.md`.

### M5 — Dashboard polish
- [x] XIRR / TWR, allocation breakdowns, income chart, merged holdings (#40–#42)
- [x] JSON export/import, backup docs (#43; `docs/backup.md`)

Implementation decisions: `docs/adr/0010-dashboard-returns.md`,
`docs/adr/0011-allocation-and-merged-holdings.md` and `docs/adr/0012-household-export.md`.

## v2 — each item gets its own design session before building

| Item | Decisions already made |
|---|---|
| AI assistant | LiteLLM (provider-agnostic incl. Ollama), read-only tools over the engine and portfolio, opt-in per household, LLM never does arithmetic. |
| Bank-statement analysis | Feeds the "monthly spend" input; upload last 12 months, AI categorisation. |
| Historical backtests | Needs a licensed or free returns dataset. |
| Gilt ladders | Per-holding "hold to maturity" flag → deterministic coupon/redemption stream. |
| Stochastic mortality | ONS life tables; success weighted by survival. |
| Pensions in IHT (from April 2027) | Legacy objective. |
| Spending guardrails | Builds on essential/discretionary split. |
| Native builds | Expo; bearer-token sessions in SecureStore. End-to-end tests on Android/iOS with Maestro, reusing the flows of the web Playwright suite (`e2e/`, #28). |
| ETF look-through | Region/sector; needs data source. |
| Other jurisdictions | Implement `Jurisdiction` interface. |
| Multi-tenant | Postgres RLS, Redis if horizontally scaled. |
