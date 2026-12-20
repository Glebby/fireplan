# Decision log

Outcome of the initial design session (December 2026). Each entry: decision — short rationale.

## Foundations
1. **Self-hosted, single household**, `household_id` in schema — avoids SaaS regulatory/security load; multi-tenant stays possible.
2. **People and tax wrappers are first-class**; DB pension is an income stream — UK access ages and taxation dominate *when* you can retire.
3. **Transaction ledger** is the source of truth, with opening-balance transactions — enables cost basis and TWR/MWR; start from a snapshot.
4. **GBP base, multi-currency**, GBX explicit, ECB FX — avoids 100× pence bugs.
5. **Pluggable price providers** (Yahoo default, EODHD optional, manual), **ISIN identity**, bonds modelled properly.
6. **Expo universal app, web-first**.
7. **Simulation in Python** (NumPy) — one engine, one test suite, reusable by AI.
8. **Deterministic + Monte Carlo in v1**, historical in v2; all in **real terms**.
9. **AI via LiteLLM**, read-only tools, opt-in, local models; the LLM never does arithmetic. (v2)
10. **v1 = portfolio + planner**; bank-statement analysis, AI, backtests, native builds in v2.
11. **AGPL-3.0**, CLA for dual-licensing option.

## Platform
12. **OIDC (Google preset) + email allowlist**, first user admin, PKCE, local admin password fallback.
13. **Tags** for account groups plus built-in groupings (owner, wrapper, provider, currency).
14. **Dashboard v1** content as in spec; **materialised daily valuations**.
15. **Staged, previewed, idempotent imports** with remembered instrument mappings.
16. **Procrastinate** (Postgres queue) in a separate worker container.
17. **Secrets encrypted at rest** with `FIREPLAN_SECRET_KEY`; never returned to the client.
18. **Monorepo**, generated typed API client, pnpm + uv.

## Planner
19. **Generic cash-flow streams** for income, one-offs and contributions; state-pension preset derives SPA from DOB.
20. **Spending phases** (go-go/slow-go/no-go) + simple %-decline mode; **essential/discretionary** split.
21. **Simplified UK tax** in v1 with withdrawal-order heuristic; rUK/Scottish bands per person; versioned thresholds. Pensions-in-IHT deferred.
22. **Per-asset-class returns** from real allocation; Student-t correlated draws; optional glide path.
23. Outputs: fan chart, income sources, depletion ages, success probability.
24. **Saved scenarios**, live by default, optional pinned snapshot, 2–3 compared.
25. **Two modes**: A (age → spend), B (spend → age); toggle carries the solution.
26. **Sustainable** = ≥ N% (default 90%) of paths keep liquid assets ≥ legacy floor (default £0) to horizon (default 95 of the younger). Home excluded. Deterministic figure shown alongside.
27. Spend is **net, monthly, today's £**; profile scaled as ratios; essentials coverage reported.
28. Solver varies the **primary person's** retirement age (default: you); optional linked mode.
29. **Pre-retirement: contributions only**; post-retirement: all streams vs spend.
30. **Monthly steps, common random numbers, bisection**, < 300 ms; 2k paths on drag, 10k on release.
31. **Infeasible** → nearest alternatives + lever sensitivities.
32. **Survivor scenario** option in v1 (default off); stochastic mortality v2.

## Assets, assumptions, quality
33. **Manual valuation accounts**; property excluded from the planner by default.
34. **Corporate actions**: split/consolidation + rename/merge; ERI ignored.
35. **Gilt "hold to maturity"** cash flows — v2.
36. **Assumptions as versioned config**: CPI 2.5%, fiscal drag, state pension real growth 0% default, fees + OCF, annual rebalancing.
37. **UK only behind a `Jurisdiction` interface**.
38. **Engine tests**: golden, Hypothesis properties, fixed-seed snapshots.
39. **JSON export/import** + `pg_dump` docs.
40. **GHCR images**, Compose, HTTPS via the user's reverse proxy.
41. **Broker parsers from user-supplied scrubbed samples** (`samples/`, git-ignored).
42. **Not-financial-advice disclaimer**; results show assumptions.
43. **Build order**: skeleton → ledger core → planner → brokers → dashboard polish.
44. **Market presets**: hand-set, cited, informed by long-run history and published forward-looking assumptions; user signs off.
45. **NativeWind** + small in-house components.
46. **"fireplan" as working name**; public name TBD (name clashes found).
47. **v2 items each get their own design session**.

## Architecture details
48. **NUMERIC/Decimal** in the ledger; money as JSON strings; floats only in the engine.
49. **Engine is a pure, standalone package** (`/engine`).
50. **Solves off the event loop** (`anyio.to_thread`, limit ~2, stale requests superseded).
51. **Raw import sources kept** as `bytea`; re-parse and batch undo.
52. **Household isolation in the repository layer** + tests; RLS later if multi-tenant.
53. **App-issued sessions** after OIDC (cookie on web, bearer on native).
54. **TanStack Query** + local slider state (Zustand).
55. **`seed-demo`** fictional household.
56. **Observability**: JSON logs without financial data, health endpoints, optional Sentry, job-status UI.
57. **No Redis / Mongo / TimescaleDB** — Postgres covers queue, cache backing, JSONB, time series at this scale.
