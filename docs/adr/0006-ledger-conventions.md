# ADR 0006 — Ledger conventions

**Status:** accepted · 2026-12 (M2)

Implementation choices within the agreed spec (§4) and ADR 0002.

## Decision
- **Signed rows, one account each.** `quantity` is the signed change in units of `instrument`;
  `amount` the signed change in cash, in `currency` (the settlement currency, which may differ from
  the account's). Holdings and cash balances are plain sums. *Amended by ADR 0008:* cash is only
  tracked from an account's first cash event; before that, cash amounts are external flows. Sign rules per type live in
  `fireplan.portfolio.ledger` and are enforced by the API; importers normalise unsigned broker data.
- **Multi-row events are linked.** An FX conversion is two `fx` rows; a transfer between accounts is
  a `transfer_out` + `transfer_in` pair. Both legs share a `link_id` and are deleted together.
- **Units without a cash leg** (`opening_position`, in-specie `transfer_in`) carry an optional
  `book_cost`. A `split` is a quantity change with no amount and no cost.
- **Book cost** is a pooled average cost in the base currency, using trade-date FX.
- **Derived values keep full precision internally** (average cost after a partial sell, FX
  crosses) and are rounded to 6 places (half-even) only in API responses (`DecimalOut`) and when
  materialised. Request values with more than 6 places are still rejected.
- **Instruments are per household** (unique on ISIN + quote currency, because one ISIN trades on
  several lines in different currencies). A built-in catalogue supplies defaults. Prices are per
  instrument; manual prices are never overwritten by providers.
- **Joint accounts** have no owner (`owner_person_id` is NULL). A person who owns accounts can't be
  deleted.
- **FX** is stored as ECB reference rates (units per EUR) and crossed on demand. GBX converts as
  GBP / 100. Lookups use the latest rate on or before the date.
- **Valuation fallbacks**: market close on or before the date → last trade price → book cost
  (flagged `estimated`).
- **Dedupe hash**: SHA-256 of account, date, type, instrument, normalised quantity and amount, and
  currency. Repeated identical rows are told apart by occurrence count, not by a unique constraint.
  A broker transaction ID (`external_id`) is unique per account.
- **Daily valuations** are rebuilt per household by a background job (coalesced with a Procrastinate
  queueing lock) after any change; live holdings and summaries are computed directly from the ledger.
- **Manual accounts**: the first valuation counts as the opening contribution; later changes count
  as growth (contributions into workplace pensions aren't known in v1).
- **Yahoo closes are split-adjusted**; the fetcher un-adjusts them with Yahoo's split events because
  the ledger records splits explicitly.

## Consequences
- The UI enters unsigned numbers and applies signs by type.
- Editing one leg of a linked pair is refused; delete and re-enter instead.
