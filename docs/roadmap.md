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
- [ ] `docs/assumptions.md` with sourced market presets — drafted, **awaiting sign-off** (open
      questions in §7; bond/cash/property/commodity rows provisional)
- [x] `Jurisdiction` interface + UK rules (tax, PCLS/LSA, access ages, SPA, survivor rules)
- [x] Cash-flow streams + contributions
- [x] Engine: monthly MC (Student-t, correlated), deterministic, glide path, fees, rebalancing
      (glide path is in the engine and API but has no UI or dedicated test yet)
- [x] Solvers: Mode A (spend) / Mode B (age), infeasibility + lever sensitivities, survivor option
- [x] Saved scenarios (live or frozen pots) + comparison of 2–3
- [ ] Golden, property and snapshot tests — golden and property tests done; no snapshot tests yet
- [x] Planner API (`/api/planner/*`) with isolation tests; web planner screen

Implementation decisions: `docs/adr/0007-planner-engine.md`. Performance is short of the 300 ms
target for multi-pot plans (warm 10,000-path solve ~1.3–1.7 s, 2,000-path draft ~0.6 s for a
two-person, seven-pot plan); a compiled kernel (Numba) is the next step.

### M4 — Brokers
- [ ] IBKR Flex Web Service sync (query config documented)
- [ ] AJ Bell CSV parser (from samples)
- [ ] HL CSV parser (from samples)
- [ ] Split/consolidation + instrument rename/merge

### M5 — Dashboard polish
- [ ] XIRR / TWR, allocation breakdowns, income chart, merged holdings
- [ ] JSON export/import, backup docs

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
| Native builds | Expo; bearer-token sessions in SecureStore. |
| ETF look-through | Region/sector; needs data source. |
| Other jurisdictions | Implement `Jurisdiction` interface. |
| Multi-tenant | Postgres RLS, Redis if horizontally scaled. |
