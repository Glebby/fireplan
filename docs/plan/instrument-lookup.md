# Spec: online instrument lookup (M4 follow-up)

**Status:** built (issue #3). The decisions as implemented are in
`docs/adr/0009-instrument-lookup.md`; this plan is kept for history.
Agreed in planning, 2026-12-22.
**Repo:** `C:\Repos\fireplan`. Read `AGENTS.md`, `docs/adr/0008-broker-imports-and-cash-tracking.md`
and this file first. Copy this spec to `docs/` (e.g. as the basis for ADR 0009) when building.

## 0. Before starting

- The M4 work so far is **uncommitted on `main`**: cash tracking, AJ Bell transaction and holdings
  imports, the import effect card, the price and ticker checks, "Change mapping", and the schema
  check. Ask the user whether to commit it first (recommended: yes, as its own commit).
- Dev DB `fireplan` is at migration 0005. This feature adds migration **0006**.

## 1. Problem

AJ Bell exports identify funds by description only, plus an LSE ticker in the holdings file. Funds
outside the built-in catalogue (`portfolio/catalogue.py`) are created from the file alone, so they
get no ISIN and asset class `other`, and get Yahoo prices only when the file has a ticker. The
user should never have to type instrument details by hand.

## 2. Decisions (agreed)

1. **Providers:** Yahoo search is the default (free, no key; unofficial, like the Yahoo price
   endpoint already used). When `FIREPLAN_EODHD_API_KEY` is set, **EODHD search is tried first**,
   because it returns ISINs. OpenFIGI and scraping (justETF etc.) are out of scope.
2. **Asset class:** **guessed from the name** with a keyword table (§5) and stored as *guessed*.
   The UI flags guessed allocations until the user saves one. EODHD fundamentals (paid plan) are out
   of scope for now; leave room to add them as another allocation source.
3. **Privacy:** lookups are **on by default**, with a household setting to turn them off. Only
   fund names, tickers and ISINs are sent, never amounts or holdings. Never log query strings
   (AGENTS.md).
4. **Mapping rules (ADR 0008 unchanged):** names are suggest-and-confirm only; online hits are
   *suggestions*. **Exact identifier hits may auto-map:** when an import row has an ISIN or exchange
   ticker and the lookup returns **exactly one** listing on the LSE in GBP or GBX with that same
   identifier, fireplan may create the instrument and the mapping without asking (consistent with
   ISIN and ticker identity today). *Re-confirm this one point with the user at the start; it
   was proposed, not discussed in detail.*
5. If no lookup is possible (disabled, offline, nothing found), fall back to today's behaviour:
   create from the file (`api/imports.py::_instrument_for_name`).

## 3. Providers (verify response shapes when building)

Put new code in `backend/src/fireplan/portfolio/lookup.py`, using pure parsing functions plus an
async fetch layer, mirroring `market_data.py`. Use the shared `httpx.AsyncClient` pattern in
`jobs/services.py`, with its injectable transport for tests. Use short timeouts (about 5 s per call)
and treat every lookup as best effort: a provider error is a "no result", never a failed request.

- **Yahoo search:** `GET https://query2.finance.yahoo.com/v1/finance/search?q={q}&quotesCount=10&newsCount=0`.
  The relevant `quotes[]` fields are `symbol` (e.g. `BTEK.L`), `longname`/`shortname`, `exchange`
  (`LSE`), and `quoteType` (`ETF` / `MUTUALFUND` / `EQUITY`). There is **no currency or ISIN** in
  search results: get the currency from the chart endpoint's `meta.currency`
  (`market_data.fetch_yahoo` already reads it; GBp → GBX) for the chosen symbol only. Queries can be
  a ticker, an ISIN or a name.
- **EODHD search:** `GET https://eodhd.com/api/search/{q}?api_token={key}&fmt=json` returns
  `Code`, `Exchange` (`LSE`), `Name`, `Type`, `Country`, `Currency`, and `ISIN`. Its price symbol is
  `{Code}.LSE`. Check that the search API is available on the user's plan, and handle 401/402/429
  as "no result".
- A normalised hit has: `provider`, `symbol` (provider-native), `ticker`, `exchange`, `name`,
  `kind` (InstrumentKind), `currency` (GBP/GBX/USD…, may be None until resolved), and `isin` (may
  be None).

**Picking the line:** prefer exchange LSE (Yahoo `.L`, EODHD `LSE`), then GBP/GBX, then others.
When the row has a ticker, require an exact ticker match. When it has an ISIN, query by ISIN. For
names, score hits with `matching.py`, which already handles share class and line currency, applying
its `MIN_SCORE`.

## 4. Caching

Add a new household-scoped table `instrument_lookups`: `household_id`, `provider`, `query`
(normalised), `results` JSONB, `fetched_at`, unique on (household, provider, query), with a 30-day
TTL. Access it only through `repositories/` (ADR 0005), and add cross-household isolation tests.
Lookups run only on **upload/re-stage, on "create instruments", and on explicit search**, never on
every preview GET, which reads the cache only.

## 5. Asset-class guesser (pure, unit-tested)

In `portfolio/asset_guess.py`, take the name and kind and return the allocation. The first match
wins, case-insensitively:

| Keywords | Allocation |
|---|---|
| gold, silver, commodit | commodities |
| index-linked, inflation-linked, linker (with gilt) | uk_index_linked_gilts |
| gilt | uk_gilts |
| corporate, corp bd, high yield, fallen angels, credit | corporate_bonds |
| bond, aggregate, treasury | global_bonds |
| property, real estate, reit | property |
| money market, overnight, ultrashort | cash |
| emerging | em_equity |
| all-world, all world, acwi | 0.9 global_equity / 0.1 em_equity (catalogue `ALL_WORLD`) |
| ftse 100, ftse 250, ftse all-share, uk equity | uk_equity |
| any other ETF / fund / equity | global_equity |
| otherwise | other |

Note the open `us_equity` question in `docs/assumptions.md`: S&P 500 and Nasdaq funds go to
global_equity, as in the catalogue. Don't change planner assumptions (they need the user's
sign-off).

## 6. Data model (migration 0006)

- `households.instrument_lookup_enabled BOOLEAN NOT NULL DEFAULT true`.
- `instruments.allocation_guessed BOOLEAN NOT NULL DEFAULT false`. Set it to true when the guesser
  supplied the allocation, and false whenever the user saves an allocation (`PATCH /instruments/{id}`
  with `allocation`) or a catalogue entry supplied it.
- `instrument_lookups` (§4).
- Autogenerate, `ruff format`, review, and keep `alembic check` clean.

## 7. API

- `GET /api/household` / `PATCH /api/household`: add `instrument_lookup_enabled`.
- `InstrumentOut`: add `allocation_guessed`.
- `InstrumentSuggestionOut`: add `source: "household" | "catalogue" | "online"` and, for online
  hits, `provider`, `symbol`, `exchange`, `ticker`, `kind` (`isin` and `currency` already exist).
- `InstrumentMappingIn`: add a third target, `online: {provider, symbol}` (exactly one of
  `instrument_id` / `catalogue_ticker` / `online`). It creates the instrument from the cached hit:
  name, ISIN, currency, kind, the price symbol (yahoo or eodhd source), `price_source`, and the
  guessed allocation. If a household instrument already has that ISIN and currency or that symbol,
  it is reused.
- `POST /api/imports/{id}/instruments` ("create instruments" / "Create new"): for each key, look up
  first (ISIN → ticker → name) and create from the best hit. Fall back to today's file-only
  creation. `create_default` stays as in ADR 0008 (identifiers, or names with no suggestions; online
  name hits count as suggestions).
- Auto-map (decision 4) happens in staging after resolve. Rows with an identifier that are still
  unmapped get one lookup; a single exact LSE sterling hit creates the instrument and remembers the
  mapping, then rows resolve again.
- `GET /api/instruments/lookup?q=` (new): online search for the Instruments page's "Add instrument".
  It returns normalised hits, uses the cache, and responds 409 (or an empty list with a flag) when
  lookups are disabled.
- Run `pnpm api:generate` and commit `openapi.json` + `schema.ts`.

## 8. Frontend (`apps/mobile`)

- Import preview, unmapped card: online suggestions with an "Online" badge (`ticker · exchange ·
  currency`, ISIN when known). Clicking one maps via `online`. "Create new" and "Create N
  instruments" are unchanged in the UI but now use the lookup.
- Instruments page: a "Asset class guessed — check" badge and filter. Saving an allocation clears
  it. "Add instrument" gets an online search, next to the catalogue search.
- Settings: a toggle for "Look up instruments online (Yahoo; EODHD if configured)", with a one-line
  note that fund names are sent and amounts never are.
- Planner (optional, small): a notice when a pot holds instruments with guessed allocations.

## 9. Tests (no real network)

- Provider parsers, with recorded-shape fixtures (fictional names) for Yahoo search, Yahoo chart
  `meta.currency` and EODHD search.
- Line picking (LSE sterling first, exact ticker or ISIN), the "exactly one exact hit" auto-map rule,
  and that names never auto-map.
- The asset guesser table, including the all-world split and the default.
- Fallback when a provider errors, times out or returns 402, or when lookups are disabled (no HTTP
  calls at all: assert with a transport that fails the test if called).
- Cache hits and TTL; cross-household isolation for `instrument_lookups`, `/instruments/lookup` and
  the household setting (`test_isolation_portfolio.py` style).
- `allocation_guessed` is set on creation and cleared on an allocation save.
- The full check list from AGENTS.md: ruff, mypy, pytest, typecheck, lint and `build:web`.

## 10. Docs

- New ADR `docs/adr/0009-instrument-lookup.md` covering the decisions in §2, the providers, caching,
  the guesser and privacy. Amend ADR 0008 ("Create instruments" now looks up first), add a roadmap
  item under M4, and add an outbound-calls note to the README or privacy docs (Yahoo or EODHD
  receive instrument names, tickers and ISINs).

## 11. Acceptance (user's real files, local only; never print amounts)

- On the AJ Bell holdings file, "iShares Nasdaq US Biotech ETF USD Acc GBP (LSE:BTEK)" is
  auto-created (one exact LSE hit), or suggested if the user doesn't confirm decision 4. It gets
  name, kind ETF, currency, a Yahoo or EODHD symbol, an ISIN when EODHD is configured, and
  allocation global_equity (guessed).
- In the transaction history, the four sold funds (NASDAQ 100, Core MSCI World, MSCI World Dist,
  Fallen Angels) get online suggestions where the listings still exist. "Create N instruments"
  fills them from the lookup (Fallen Angels → corporate_bonds, guessed), or falls back to file-only
  creation when nothing is found.
- With lookups turned off in Settings, behaviour is exactly as today and no outbound lookup calls
  are made.

## 12. Build order

1. Migration 0006, models, the household setting and `allocation_guessed`.
2. `lookup.py` (providers, normalisation, line picking) with the cache repository and tests.
3. `asset_guess.py` with tests.
4. Imports: online suggestions, the `online` mapping target, lookup-first creation, auto-map in
   staging.
5. `/instruments/lookup`, then the Instruments page, Settings and import preview UI.
6. Docs (ADR 0009 and the amendments), full checks, then a browser test on `fireplan_test` with the
   demo seeded and fictional files (the network can stay mocked by not setting a real key; for a
   manual Yahoo check, use fictional or well-known public tickers only).
