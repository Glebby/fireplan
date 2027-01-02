# fireplan

**Self-hosted, open-source household portfolio tracker and UK retirement planner.**

> ⚠️ Early development (milestone 1 of 5). Not usable for real planning yet.
> *Working name — a public name will be chosen before the first release.*

fireplan consolidates your investments across brokers (ETFs, bonds, stocks, pensions, cash) into one
view, then uses that real portfolio to answer two questions:

1. **What can I spend?** For a retirement age, the sustainable monthly spend (net, in today's money).
2. **When can I retire?** For a monthly spend, the earliest sustainable retirement age.

It models UK tax wrappers (ISA, SIPP, GIA, LISA, DB pensions), pension access ages, the State Pension,
a partner's income, and spending that changes over retirement, using Monte Carlo simulation alongside
deterministic projections.

- **Spec:** [`docs/spec.md`](docs/spec.md) · **Roadmap:** [`docs/roadmap.md`](docs/roadmap.md) ·
  **Decisions:** [`docs/decisions.md`](docs/decisions.md), [`docs/adr/`](docs/adr/)

## Not financial advice

fireplan produces estimates based on assumptions you can see and change. It is not regulated financial
advice. Markets, tax rules and your circumstances change. Consider speaking to a regulated financial
adviser before making decisions.

## Stack

| Part | Tech |
|---|---|
| App (web first, mobile later) | Expo + Expo Router, NativeWind, TanStack Query — `apps/mobile` |
| API | FastAPI, SQLAlchemy 2 (async), Alembic, Pydantic v2 — `backend` |
| Simulation engine | Pure Python + NumPy — `engine` |
| API client | Generated from OpenAPI — `packages/api-client` |
| Database | PostgreSQL (the only datastore) |

## Self-hosting

Requirements: Docker with Compose.

```sh
cp .env.example .env
# Edit .env:
#   FIREPLAN_SECRET_KEY      long random string (docker compose run --rm backend fireplan gen-secret)
#   POSTGRES_PASSWORD        anything strong
#   FIREPLAN_PUBLIC_URL      the URL you open fireplan at, e.g. https://fireplan.example.com
#   FIREPLAN_FRONTEND_URL    same as FIREPLAN_PUBLIC_URL
#   FIREPLAN_CORS_ORIGINS    empty
#   FIREPLAN_ALLOWED_EMAILS  who may log in
#   Google client ID/secret (below)
docker compose up -d
```

The app listens on port 8080 (`FIREPLAN_PORT`). Put HTTPS in front of it. For a household instance
you probably don't want it on the public internet: **Tailscale** (`tailscale serve`) or
**Cloudflare Tunnel + Access** are good options; Caddy or Traefik work too.

### Google login

1. Google Cloud Console → APIs & Services → Credentials → *Create OAuth client ID* → *Web application*.
2. Authorised redirect URI: `<FIREPLAN_PUBLIC_URL>/api/auth/callback/google`
   (Google requires HTTPS except for `http://localhost`).
3. Put the client ID and secret in `.env`.

The **first allowed email to log in becomes the household admin**, and can invite other members.
Any other OIDC provider (Authentik, Keycloak, Entra ID, …) can be configured with `FIREPLAN_OIDC_*`.
A break-glass local admin login is available via `FIREPLAN_LOCAL_ADMIN_EMAIL` and
`FIREPLAN_LOCAL_ADMIN_PASSWORD_HASH` (create the hash with `fireplan hash-password`).

### Market data

The `worker` service fetches exchange rates (ECB, via Frankfurter) and closing prices (Yahoo
Finance by default) every evening at 22:30 UK time (`FIREPLAN_DAILY_REFRESH_CRON`), and
recalculates daily valuations after every change. *Refresh now* on the dashboard runs it on
demand. For instruments Yahoo doesn't cover, set `FIREPLAN_EODHD_API_KEY` and choose EODHD as
the instrument's price source, or enter prices manually.

**Outbound calls.** Besides the price and FX fetches above, fireplan looks up instruments it
doesn't know online when you import a file, create instruments from it, or use *Search online* on
the Instruments page. Yahoo Finance's search is used, and EODHD's first when
`FIREPLAN_EODHD_API_KEY` is set (it returns ISINs). Only fund names, tickers and ISINs are sent,
never amounts or holdings. Results are cached for 30 days. A household admin can turn lookups
off in Settings; fireplan then makes no lookup calls at all. A new Yahoo-priced instrument also
gets its recent closes from Yahoo straight away, so it isn't valued at an old trade price until
the next refresh (run the `worker` service for the full price history).

To try fireplan with fictional data first, create a separate demo household, then log in as
`demo@example.com` using the local admin login (set `FIREPLAN_LOCAL_ADMIN_EMAIL` to that address):

```sh
docker compose exec backend fireplan seed-demo
```

### Backups

All data lives in Postgres, including the raw files you import:

```sh
docker compose exec -T postgres pg_dump -U fireplan -Fc fireplan > fireplan-$(date +%F).dump
```

Keep `FIREPLAN_SECRET_KEY` with your backups: IBKR Flex tokens are encrypted with it. How to
restore, and when to use the household JSON export (Settings) instead, is in
[docs/backup.md](docs/backup.md).

## Development

See [`docs/development.md`](docs/development.md).

## Licence

[AGPL-3.0-only](LICENSE). Contributions are accepted under a contributor licence agreement, see
[`CONTRIBUTING.md`](CONTRIBUTING.md).
