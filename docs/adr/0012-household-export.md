# ADR 0012 — Household JSON export and import

**Status:** accepted · 2027-01 (M5; issue #43)

## Context

Spec §Data ownership promises a one-click JSON export and import of the whole household
(decision 39), alongside a `pg_dump` recipe (`docs/backup.md`). A deployment has one household
(login joins the first one), so an import goes into the importing admin's own household.

## Decision

- **What's in the file** (`fireplan/transfer/format.py`, `format_version` 1): household
  settings, people, tags, providers, accounts (tags, valuations, IBKR sync holds), instruments
  (symbols, allocation, **all** prices, fetched and manual), transactions, import batches (options,
  original files as base64, staged rows) and planner scenarios (params, pinned pots).
- **What's left out** (`SKIPPED_TABLES`; a test fails if a new household table is in neither
  list): logins and invitations (user decision, Jan 2027: no emails in the file, members are
  re-invited), job history, daily valuations (rebuilt by the revalue after an import), the online
  lookup cache, and secrets. IBKR Flex credentials are never exported. The import reports which
  providers need them entered again.
- **Only into an empty household**, never merged: refused (409) if any of the household's data
  tables has a row. The household row is locked for the import, so two imports can't race.
  Settings (name, base currency, jurisdiction, lookup opt-out) come from the file.
- **Whole-file checks before writing** (422 on failure, never 500): JSON, `format` and
  `format_version`, a strict model (`extra="forbid"`, decimals as strings with at most 6 places,
  timezone-aware timestamps), unique ids, every reference inside the file, one primary person
  and one default scenario, valid base64, and scenario params and pots that the planner models
  accept. Other database constraints (e.g. duplicate broker account ids) end in a rollback and a
  422. The import runs in one transaction.
- **New ids**: every object gets a fresh UUID, also where ids sit inside JSON (scenario params
  and pots, import options, whose keys can be file ids, and import row data). Link ids get one
  new id each. Transaction dedupe hashes include the account and instrument ids, so they're
  recomputed. Import row hashes are never read; they're stored empty and refilled when a staged
  import is next resolved. `created_at` and import commit/undo times are kept.
- **Deterministic files**: lists are sorted by content (not by id), and rows nothing refers
  to are nested in their parent without an id. Two exports of the same data therefore differ only
  in ids and `exported_at`. The round-trip test (the demo plus imports, credentials and a pinned
  scenario, exported, imported and exported again) compares them that way.
- **Limits**: files up to 100 MB, read into memory. Bigger households use `pg_dump`.
- **Admin only** (`AdminUserDep`) for both endpoints. The app's Settings has an "Export and
  import" card. Download and upload are web-only until native builds (v2).

## Consequences

- A household can move between deployments, and the file is a readable copy its owner keeps.
- Adding a household table needs a format decision (export it or add it to `SKIPPED_TABLES`).
  A change to the format's shape needs a new `format_version`, and this server keeps reading
  the old one(s).
- The file holds the whole financial history in plain text. The Settings card and
  `docs/backup.md` say so.
