# fireplan: agent notes

Self-hosted, open-source (AGPL-3.0-only) household portfolio tracker and UK retirement planner.
Working name; the public name is still to be decided.

## Keep the user involved

If there are ambiguities or few variants of a solution, stop and ask the user.

## Read first

- `docs/spec.md`: the agreed v1 spec. `docs/decisions.md`: 57 numbered decisions. `docs/adr/`: ADRs.
- `docs/roadmap.md`: milestones and status. **M1 (skeleton), M2 (ledger core), M3 (planner v1; web only,
  `docs/assumptions.md` signed off), M4 (brokers) and M5 (dashboard polish) are done.** v1 is
  feature-complete; next are the v2 items, each after its own design session.
  M2 implementation decisions are in `docs/adr/0006-ledger-conventions.md`; M3 engine conventions in
  `docs/adr/0007-planner-engine.md`; M4 in `docs/adr/0008-broker-imports-and-cash-tracking.md` and
  `docs/adr/0009-instrument-lookup.md` (online instrument lookup). M5 (#40–#43):
  dashboard returns and charts follow `docs/adr/0010-dashboard-returns.md`, allocation and
  merged holdings `docs/adr/0011-allocation-and-merged-holdings.md`, the household JSON export
  `docs/adr/0012-household-export.md` (backups: `docs/backup.md`).
- `docs/development.md`: setup, checks, migrations, API client generation.
- Decisions were made in a design session with the user. Don't relitigate them; raise concerns
  explicitly. v2 features each get their own design ("grill") session before building.

## Layout

`backend/` (FastAPI, package `fireplan`) · `engine/` (pure `fireplan_engine`, no I/O) ·
`packages/api-client/` (generated) · `apps/mobile/` (Expo SDK 58, Expo Router, NativeWind 4, TanStack Query) ·
`e2e/` (Playwright end-to-end tests of the web app) · `docker/` · `docs/`. uv workspace (Python) + pnpm workspace (JS).

## Conventions (enforced by review/CI)

- Money: `NUMERIC(20,6)` / `Decimal` / JSON strings. Floats only inside `engine` (ADR 0002).
  Request fields use the strict `DecimalStr` (rejects >6 places); response fields the server
  _computes_ (FX conversions, average cost) use `DecimalOut`, which rounds to 6 places. The app
  formats these strings without floats (`apps/mobile/src/lib/money.ts`).
- Household-owned tables are accessed only through `repositories/` (ADR 0005), and every new
  household-owned endpoint needs cross-household isolation tests. A new household-owned table
  must be added to the JSON export (`fireplan/transfer/`) or to `SKIPPED_TABLES` (ADR 0012).
- Never log amounts, holdings, tokens or query strings. Fixtures use fictional data only (`example.com`).
- After any API change: `pnpm api:generate` and commit `openapi.json` + `schema.ts` (CI checks freshness).
- Migrations: autogenerate, `ruff format` them, review; CI runs `alembic check`.
- State-changing requests need the `X-Fireplan-Client` header (CSRF guard); the api-client sends it.
- Outbound calls made while serving a request (online instrument lookups, ADR 0009) go through
  `app.state.http`; tests get an offline fake network (`network` fixture), so no test touches the
  real internet. Lookups respect the household's `instrument_lookup_enabled`.
- Planner simulation rules exist twice: the Numba kernel (`engine/.../kernel.py`) and the NumPy
  reference (`simulate.py` / `plan.py`, also used for the income table). Change both;
  `engine/tests/test_kernel.py` compares them. Planner assumptions changes need the user's sign-off
  (`docs/assumptions.md`).
- End-to-end tests (`e2e/`, `docs/development.md`) use only the `fireplan_e2e` database, which each
  run resets and seeds with the demo. Pages must be free of console errors and unexpected HTTP
  errors (declare expected ones with `expectErrors`). Find elements by role, label or text, as
  users do. A UI change that alters a flow updates its spec in the same PR. A known bug gets a
  `test.fail(true, "#N: ...")` test that points at its issue.

## Checks before committing

```
uv run ruff format . ; uv run ruff check . ; uv run mypy backend/src engine/src backend/tests e2e/server ; uv run pytest
pnpm test ; pnpm typecheck ; pnpm lint ; pnpm --filter @fireplan/mobile build:web
pnpm e2e        # for app, API or auth changes; CI runs it on every PR
```

## GitHub workflow (user decision, Dec 2026)

Repo: `SQLwallet/fireplan` (private; moved from `Glebby/fireplan`, whose URLs redirect). Every task gets an issue, and changes reach `main` only through a PR.
Free-plan private repos can't enforce branch protection, so this is a convention: follow it.

1. **Issue first.** For each new task, create an issue with `gh issue create`: context, acceptance
   criteria as a checklist, and labels (`bug`, `enhancement`, `documentation`, ...). Tell the user its
   number. If the task already has an issue, use that one. Spin-off work found mid-task gets its own issue.
2. **Branch** off up-to-date `origin/main`, named `<type>/<issue>-<slug>` (e.g. `feat/12-hl-import`,
   `fix/15-fx-rounding`). Never commit to `main` directly. If the main checkout has someone else's
   uncommitted changes, work in a separate `git worktree` instead of switching its branch.
3. **Commit** with `type(scope): summary` messages (`feat`, `fix`, `docs`, `refactor`, `test`, `chore`).
   Run the checks above before pushing.
4. **PR**: `gh pr create` (no `--reviewer`). Use a `type(scope): summary` title. The body says what
   changed and why, how it was tested, and `Closes #N`.
5. **A code-review subagent gates the merge** (user decision, Dec 2026; it replaces Copilot, which
   has no review credits left). Once the PR is open, start a subagent for an adversarial review of
   its diff:
   - Give it the checkout path and branch (a worktree, if you use one) and the diff command
     (`git diff origin/main...HEAD` after `git fetch`).
   - Give it the issue's context and agreed decisions (not to be relitigated), the key files, the
     Conventions section above, and what to hunt for: correctness, data loss, household isolation,
     concurrency, 500s instead of 4xx, bypassable limits, API/client mismatches, frontend bugs and
     missing tests.
   - It reviews only: no edits, commits or pushes, and never touches the `fireplan` DB. It may run
     pytest (which truncates `fireplan_test`), but not while your own checks or a UI test use that DB.
   - It reports numbered findings with severity, file:line, a failing scenario and a fix.

   Address every finding: fix it on the branch, or explain in a PR comment why not. Push the fixes,
   then resume the same subagent (pass its session ID) for another round on the new commits
   (`git diff <last reviewed commit>..HEAD`; the whole `origin/main...HEAD` again if the branch was
   rebased or `main` merged in), listing any findings you declined and why; it doesn't raise those
   again unless the reasons are wrong. If you declined every finding and pushed nothing, the round
   counts as clean once the PR comment explains why. Repeat until a round has no new findings, then
   summarise the rounds and their outcome in a PR comment.
6. **Merge**: when CI is green and the latest review round has no new findings,
   squash-merge it yourself (`gh pr merge --squash --delete-branch`); no need to ask each time. If CI
   fails, fix it on the branch. Don't merge red or skip checks. Then update the local `main` and remove
   any worktree you created.

## Environment (Windows dev machine)

- Shell is Windows PowerShell 5.1. `Set-Content -Encoding utf8` writes a **BOM**, and `Get-Content`
  round-trips mangle non-ASCII text (em dashes) and break TOML. Edit files with the file tools, or with
  Python `write_text(..., newline="\n")`. Inline `python -c` scripts with quotes or backticks get mangled
  by PowerShell; write a temp script instead.
- `uv` may not be on PATH: use `python -m uv ...` (unless the venv is activated, in which case call
  tools directly, e.g. `uvicorn ...`).
- GitHub CLI (`gh`) is installed via winget. If a shell started before the install can't find it,
  refresh PATH: `$env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')`.
  The user runs `gh auth login` themselves. Issues, branches, PRs and merges follow "GitHub workflow" above;
  anything else that publishes (repo settings, visibility, releases, tags) needs their go-ahead.
- Use `127.0.0.1`, not `localhost`, in DB URLs (IPv6 resolution makes each connection take ~2 s).
- Node 26 LTS (`.node-version`). TypeScript 7 (the native port) lacks the compiler API, so
  `packages/api-client` pins `typescript@^5` for openapi-typescript; the app uses TS ~6.0 (Expo SDK 58).
- Dev Postgres: `docker compose -f docker/compose.dev.yml up -d` (DBs `fireplan` + `fireplan_test`).
  Dev servers: API `:8000`, Expo web `:8081`. Docker Desktop VM has ~2 GB RAM (the web image build
  caps Metro workers).
- A long-running `pnpm web` (Expo dev server) writes broken typed routes on Windows for route files
  created after it started, so `pnpm typecheck` fails on valid hrefs. Restart it, or run `build:web`,
  which regenerates `.expo/types/router.d.ts` correctly. Don't "fix" the hrefs.
- While the user's `pnpm web` runs in the main checkout, `pnpm add` there can fail with
  "failed to rename staging directory … concurrent package import did not settle" (Metro watches
  `node_modules`). Work in a `git worktree` (its own `node_modules` and `.venv`) instead of
  stopping their server.
- The dev DB `fireplan` holds the user's real data. For UI testing, prefer the e2e stack
  (`pnpm e2e`, its own `fireplan_e2e` DB). For manual checks, seed the demo
  (`fireplan seed-demo`) into `fireplan_test` and run a separate API on another port.
- The Numba kernel compiles on first use (~15–20 s; then cached in `__pycache__`, ~1 s). The
  first engine test or solve in a fresh checkout is slow; that's expected.
- `.env` holds the user's real config (Google OAuth client, local admin). Never print its values.

## Outstanding items

- [ ] **NativeWind 4.2.7 officially supports Expo SDK ≤ 57.** It works on web with SDK 58, but before
      native builds (v2) either move to NativeWind 5 (RC as of Dec 2026) or pin Expo SDK 57.
- [ ] **Native end-to-end tests (v2):** once native builds exist, add Maestro flows for Android/iOS
      that mirror the web Playwright specs in `e2e/` (user decision, Dec 2026: Playwright for web
      now, Maestro for native later).
- [ ] **No git remote yet.** When the repo goes to GitHub: replace the placeholder image registry
      `ghcr.io/fireplan` in `docker-compose.yml` (`FIREPLAN_IMAGE_REGISTRY` default) and README; confirm
      the GitHub Actions versions in `.github/workflows/*.yml` (checkout@v4, setup-uv@v6, etc.) on the
      first CI run; check `pnpm/action-setup` picks up `packageManager`.
- [ ] **Public project name**: "FIREPlan" / "FIRE Plan" already exist as apps in the same category;
      choose a distinct name before the first public release.
- [ ] **CLA process** (e.g. CLA Assistant) before accepting external contributions.
- [ ] **Broker samples for M4**: AJ Bell, HL (SIPP) and IBKR Flex XML (`samples/fireplan*.xml`,
      one GBP account, 2022–2026) are in `samples/` (git-ignored) and parsed. Still needed: HL
      ISA/fund-account exports for row types a SIPP doesn't have, and IBKR samples with
      withholding tax, non-split corporate actions or other asset categories (error rows until
      then).
- [ ] **Planner request latency**: each `/planner/solve` rebuilds the live pots from the ledger
      (~0.25–0.5 s on the demo) before the ~0.2–0.3 s solve. Cache pots per household and ledger
      state if this feels slow on real data.
- [ ] **Running `pytest` truncates `fireplan_test`**, including a seeded demo household. Re-run
      `seed-demo` there before UI testing.
- [ ] Optional: add uv's Scripts dir to the user PATH (user hasn't decided).
- [ ] Untested so far: the real Google OIDC round-trip, and non-admin read-only views in the app
      (the e2e suite signs in as the local admin only).
      M2 UI was exercised on web only: native `Select` (modal list) is untested and native
      `FilePicker` is a stub (CSV upload is web-only until v2).
- [ ] **M3 asset classes**: there is no `us_equity` class, so S&P 500 ETFs (VUSA, CSP1) are
      catalogued as `global_equity`. Decide during the M3 assumptions work whether that's acceptable.
