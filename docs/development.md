# Development

## Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/)
- Node 26 LTS (see `.node-version`; 22.13+ works) and pnpm
- Docker (for Postgres)

## First run

```sh
cp .env.example .env
uv run fireplan gen-secret            # paste into FIREPLAN_SECRET_KEY
docker compose -f docker/compose.dev.yml up -d   # Postgres on 127.0.0.1:5432 (+ fireplan_test DB)

uv sync --all-packages
uv run fireplan migrate
uv run uvicorn fireplan.main:create_app --factory --reload --port 8000

pnpm install
pnpm web                              # Expo dev server on http://localhost:8081
```

To log in without Google during development, set a local admin in `.env`:

```sh
uv run fireplan hash-password
# FIREPLAN_LOCAL_ADMIN_EMAIL=dev@example.com
# FIREPLAN_LOCAL_ADMIN_PASSWORD_HASH=<hash>
```

> Windows: use `127.0.0.1`, not `localhost`, in database URLs, because IPv6 resolution makes every
> connection slow.

### Background worker

Prices, FX and daily valuations run in a [Procrastinate](https://procrastinate.readthedocs.io/)
worker. Without it, jobs queue up in Postgres and run once it starts:

```sh
uv run fireplan worker
```

Job history is in the `job_runs` table and on the dashboard. Procrastinate's own schema is
created by migration `0003`, which runs Procrastinate's bundled SQL migrations by name. When
upgrading Procrastinate, add a new Alembic migration that applies any new SQL files it ships
(see `procrastinate.contrib.alembic`).

### Demo data

```sh
uv run fireplan seed-demo                     # fictional household, admin demo@example.com
uv run fireplan seed-demo --replace           # delete and recreate it
```

The demo household is separate from yours. To log in as its admin, point the local admin login at
it (`FIREPLAN_LOCAL_ADMIN_EMAIL=demo@example.com` plus a password hash). Seed it into the test
database (`FIREPLAN_DATABASE_URL=...fireplan_test`) if you'd rather keep it out of your dev data.

> Windows + Expo: the dev server's file watcher registers route files created *while it runs*
> with backslash paths, and then writes broken typed routes (`/accounts/index`, no dynamic
> segments) to `apps/mobile/.expo/types/router.d.ts`, so `pnpm typecheck` fails on valid links.
> Restart `pnpm web` after adding route files; `expo export` (`build:web`) regenerates them
> correctly.

## Checks

```sh
uv run ruff format . && uv run ruff check .
uv run mypy backend/src engine/src backend/tests e2e/server
uv run pytest                        # needs the dev Postgres (uses the fireplan_test database)

pnpm test                            # frontend unit tests (jest-expo)
pnpm typecheck && pnpm lint
pnpm --filter @fireplan/mobile build:web
pnpm e2e                             # end-to-end tests (see below)
```

The first engine test run compiles the planner's Numba kernel (~15–20 s); later runs load it from
`__pycache__`.

### Planner snapshots

`engine/tests/test_snapshots.py` compares whole fixed-seed solves with
`engine/tests/snapshots/solves.json`. When a change is meant to move the answers (a new rule, new
assumptions), regenerate the file and review its diff before committing:

```sh
FIREPLAN_UPDATE_SNAPSHOTS=1 uv run pytest engine/tests/test_snapshots.py
```

(PowerShell: `$env:FIREPLAN_UPDATE_SNAPSHOTS = "1"`, then remove it with
`Remove-Item Env:FIREPLAN_UPDATE_SNAPSHOTS`.) A snapshot failure without an intended change is a
regression.

## End-to-end tests

`e2e/` drives the web app in Chromium with [Playwright](https://playwright.dev/), against a real
API and database:

```sh
pnpm --filter @fireplan/e2e exec playwright install chromium   # once
pnpm e2e              # build the web app for the e2e API, then run the tests
pnpm e2e:test         # run again without rebuilding (after test-only changes)
pnpm e2e:test --ui    # Playwright's UI mode; --headed, -g "name" etc. work too
```

How it runs:

- **Database:** `fireplan_e2e`, never `fireplan` (your data) or `fireplan_test` (pytest truncates
  it). Each run drops its schema, migrates it and seeds the demo household. The launcher creates
  the database if it is missing and refuses any name that doesn't end in `_e2e`. Override with
  `FIREPLAN_E2E_DATABASE_URL`.
- **Servers:** Playwright starts both. The API (`e2e/server/run_api.py`) runs on
  `127.0.0.1:8010` with settings built in code, never from `.env` or `FIREPLAN_*` variables
  (it drops them; `FIREPLAN_E2E_*` stay), and signs in the demo admin with a
  fixed test password. The app is the static `expo export` build in `e2e/.app/`, served on
  `127.0.0.1:8090` like nginx serves it in production. Ports: `FIREPLAN_E2E_API_PORT`,
  `FIREPLAN_E2E_APP_PORT`. Change the API port only together with a rebuild (`pnpm e2e`),
  because the build has the API URL baked in.
- **Offline:** no worker runs, the API's outbound HTTP (`app.state.http`) fails as if offline,
  no OIDC provider is configured, and the browser blocks requests to any other origin.
- **Strict pages:** a test fails on any uncaught page error, console error or HTTP error
  response it doesn't declare with `expectErrors(...)` (see `e2e/support/fixtures.ts`).
- Tests run one at a time on the shared database. Each spec changes only its own accounts, and
  must also pass on a database earlier runs have changed (UI mode and `--repeat-each` reuse
  the servers), e.g. by using unique names and amounts instead of asserting empty lists. Most
  specs reuse the session that `auth.setup.ts` signs in; `auth.spec.ts` signs in for itself.
- A known bug can be pinned with `test.fail(true, "#N: ...")`. When the bug is fixed, the test
  starts passing, so the run reports it as an unexpected pass.

After a failure, `e2e/playwright-report/` has the HTML report and `e2e/test-results/` the traces
(`pnpm --filter @fireplan/e2e exec playwright show-trace <trace.zip>`). CI uploads both.

## Database migrations

```sh
uv run alembic -c backend/alembic.ini revision --autogenerate -m "describe change"
uv run ruff format backend/src/fireplan/migrations
uv run alembic -c backend/alembic.ini upgrade head
```

Review autogenerated migrations before committing. CI runs `alembic check` to ensure models and
migrations agree.

## API client

The TypeScript client is generated from the backend's OpenAPI schema. After changing any API route
or schema:

```sh
pnpm api:generate
```

and commit `packages/api-client/openapi.json` and `src/schema.ts`. CI fails if they are stale.

## Conventions

- **Money:** `NUMERIC` / `Decimal` / JSON strings; floats only inside `engine` (ADR 0002).
- **Household isolation:** access household-owned tables only through repositories (ADR 0005).
- **Logging:** never log amounts, holdings, tokens or query strings.
- **Engine:** no I/O, no web or DB imports (ADR 0003).
- **Fixtures:** fictional data only. Real broker exports go in `samples/` (git-ignored).
