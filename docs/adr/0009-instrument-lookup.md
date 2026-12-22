# ADR 0009 — Online instrument lookup

**Status:** accepted · 2026-12 (M4 follow-up; issue #3)

Built from the plan in `docs/plan/instrument-lookup.md`, agreed with the user on 2026-12-22. Amends
ADR 0008 ("Create instruments").

## Context

AJ Bell exports identify funds by description only, plus an LSE ticker in the holdings file.
Funds outside the built-in catalogue were created from the file alone: no ISIN, asset class
`other`, and Yahoo prices only when the file had a ticker. The user should never have to type
instrument details by hand.

## Decision

### Providers
- **Yahoo search** (`query2.finance.yahoo.com/v1/finance/search`) is the default: free, no key,
  unofficial (like the Yahoo price endpoint already used). Results carry no currency or ISIN. The
  quote currency comes from the chart endpoint's `meta.currency` (GBp → GBX), fetched only for a
  listing that is about to be used. When the query is an ISIN, Yahoo's hits are its listings for
  that ISIN and are tagged with it.
- **EODHD search** (`eodhd.com/api/search/{q}`) is tried **first when `FIREPLAN_EODHD_API_KEY` is
  set**, because it returns ISINs and currencies. It's on EODHD's free plan (1 call per search).
  Queries EODHD finds nothing for (or refuses: 401/402/429) go to Yahoo.
- **Prices come from Yahoo** whenever there's a Yahoo symbol. An EODHD hit on the LSE gets the
  Yahoo symbol `{Code}.L` and its EODHD symbol `{Code}.LSE` too, with price source `yahoo` (user
  decision: EODHD's free plan allows about 20 calls a day, which the daily price refresh would use
  up). Non-LSE EODHD hits are priced from EODHD.
- OpenFIGI, scraping (justETF etc.) and EODHD fundamentals are out of scope.
- Every lookup is **best effort**: 5 s timeout per call; an HTTP error, timeout or unparsable
  answer counts as "no result" and isn't cached. Provider errors are logged as host and status
  only.

### Queries and picking a listing
- A key is searched by its **ISIN**, else its **exchange ticker** (AJ Bell's `LSE:XXXX`), else a
  bare symbol (generic CSV without a name), else its **name**. Names are cleaned before searching
  (share class, currencies, "UCITS", "ETF", "fund"… dropped), because Yahoo finds nothing for full
  broker descriptions such as "… UCITS ETF USD Acc GBP".
- Listings are ranked **LSE first, then GBP/GBX**, then others (unknown currency sits between).
- Identifiers need an **exact match**: the same ISIN, or the same ticker on the LSE. Names are
  scored with `matching.py` (token rarity weighted over the hits and the catalogue, share class,
  line currency; an unknown currency is neutral) and must reach `MIN_SCORE`; when any good LSE
  listing exists, only LSE listings are kept.
- Identifiers the catalogue already knows aren't looked up: the catalogue line is suggested and
  created as before.

### Mapping rules (ADR 0008 unchanged for names)
- Online hits are **suggestions** (`source: "online"`), never applied for names. A hit that is a
  household instrument (same symbol, or ISIN and currency) or a catalogue line is offered as that
  instead, once. At most three online suggestions per key.
- **Exact identifier hits auto-map** (confirmed by the user at the start of the build): when a row
  has an ISIN or exchange ticker and the lookup returns **exactly one** LSE listing in GBP/GBX with
  that identifier, staging creates the instrument and remembers the mapping (ticker keys; ISIN keys
  resolve by ISIN), then resolves the rows again. A Yahoo listing's currency is resolved before
  this check.
- New mapping target `online: {provider, symbol}` on `POST /imports/{id}/mappings`: creates the
  instrument from the cached hit (name, ISIN, currency, kind, symbols, guessed split), or reuses a
  household instrument with that symbol, or that ISIN and currency, or the catalogue line.
- **Create instruments** looks up first and creates from the best listing, falling back to the
  file. `create_default` is as in ADR 0008; online name hits count as suggestions.

### When lookups run
- On **upload and re-staging** (one lookup per unmapped key, filling the cache and auto-mapping),
  on **"create instruments"**, on **mapping to an online hit** (currency only), and on explicit
  **`GET /instruments/lookup?q=`** (the Instruments page's *Search online*). The import preview
  GET reads the cache only.
- Provider calls for one upload run concurrently; the DB session is never used concurrently (cache
  reads, then HTTP, then cache writes).

### Caching
- Household-scoped table `instrument_lookups` (`household_id`, `provider`, normalised `query`,
  `results` JSONB of normalised hits, `fetched_at`), unique per (household, provider, query), **30
  days**. Chart currencies are cached under the provider `yahoo-currency`. Empty results are cached
  too; errors aren't. Accessed only through `InstrumentLookupsRepository` (ADR 0005).

### Asset-class guesser
- `portfolio/asset_guess.py`: the first matching keyword rule wins (gold/silver/commodities;
  index- or inflation-linked *with* gilt; gilt; corporate/corp/high yield/fallen angels/credit;
  bond/aggregate/treasury; property/real estate/REIT; money market/overnight/ultrashort;
  emerging; all-world/ACWI → the catalogue's 90/10 split; FTSE 100/250/All-Share/UK equity; any
  other ETF, fund or share (by kind, or "ETF"/"fund"/"equity" in the name, since file-only
  instruments rarely know their kind) → global equity; otherwise `other`). S&P 500 and Nasdaq funds are
  global equity, as in the catalogue (no `us_equity` class; see `docs/assumptions.md`).
- `instruments.allocation_guessed` is true when the guesser supplied the split, for online **and
  file-only** creations (user decision), and false for catalogue lines, user-entered splits, and
  after any `PATCH /instruments/{id}` with `allocation`. The app flags guessed splits (badge and
  filter on Instruments; a notice on the planner's pots, via `PotOut.allocation_guessed`).
- Room is left for other allocation sources (e.g. EODHD fundamentals) later.

### Privacy
- Lookups are **on by default**; `households.instrument_lookup_enabled` (Settings, admins) turns
  them off. Off means no outbound lookup calls at all and no cached suggestions: behaviour is as
  before, except that file-only instruments still get a guessed split.
- Only fund names, tickers and ISINs are sent, never amounts or holdings. Queries and URLs are
  never logged (EODHD keys travel in the query string).

### API
- `GET/PATCH /api/household`: `instrument_lookup_enabled`. `InstrumentOut.allocation_guessed`.
- `InstrumentSuggestionOut`: `source` (`household` | `catalogue` | `online`) and, for online hits,
  `provider`, `symbol`, `ticker`, `exchange`, `kind`; `currency` may be null.
- `InstrumentMappingIn`: exactly one of `instrument_id`, `catalogue_ticker`, `online`.
- `GET /api/instruments/lookup?q=`: normalised hits (LSE first) with the guessed split; **409**
  when lookups are off. `POST /api/instruments` accepts `online` (409 if the household already has
  the listing, 422 if it isn't in the cache).

### Tests
- The app's outbound HTTP client (`app.state.http`) takes an injectable transport. Tests get an
  offline fake network by default (every call fails like a dropped connection) and fake providers
  where needed; "lookups off" tests fail on any call.

### Prices for new instruments (issue #5, user decision 2026-12-22)
- A new instrument had no market prices until the next refresh *after* commit (`update_prices`
  only covers instruments with transactions), so the preview valued it at the last trade price,
  silently: a fund bought years ago looked far off the broker's figure.
- **Labels:** `ImportPositionOut.priced_by` (`market` | `trade` | `book_cost`) and `price_date`,
  with a preview warning for trade-priced positions; `HoldingOut.price_is_trade` on the account
  holdings. The app shows "trade price, <date>" under such values.
- **Immediate fetch:** after the import endpoints that change the batch (upload, options,
  mappings, create instruments) and after `POST /instruments`, Yahoo-priced instruments that
  have **no prices at all** get their last 14 days of closes (`market_data.prime_prices`):
  concurrently on the request's HTTP client (5 s timeout), best effort, failures skipped. Only
  **Yahoo**: EODHD-priced instruments wait for the refresh (free-plan quota). These are price
  fetches, like the nightly job's, so they don't depend on `instrument_lookup_enabled`.
- **Commit queues a refresh** (FX, prices, revaluation) instead of a revaluation only, and
  `update_prices` **backfills** from the first trade when the stored closes start more than a
  week after it (e.g. only the recent ones fetched at creation).

## Consequences
- Imports of funds outside the catalogue get names, ISINs (with EODHD), currencies, Yahoo symbols
  and a plausible split without typing. A guessed split can be wrong; it's visible until saved.
- Upload and "create instruments" can take up to ~5 s longer when a provider is slow.
- Yahoo's search is unofficial and may change or rate-limit; failures degrade to the previous
  file-only behaviour.
