# ADR 0011 — Allocation breakdowns and merged holdings

**Status:** accepted · 2027-01 (M5; issue #41)

## Context

The dashboard shows today's allocation by asset class, wrapper, owner, provider and currency,
and a holdings table merged across accounts (spec §Dashboard). Both follow the dashboard
selection (ADR 0010). Manual accounts (workplace pensions, property, cash) have no holdings, and
the planner's mix for them is set per scenario rather than per account.

## Decision

- **Values:** live from the ledger in the base currency, as `/portfolio/summary` computes them:
  positions at their latest price (book cost when there's none, flagged estimated), cash by
  currency, and manual accounts at their latest valuation. So the Holdings total equals the
  portfolio total for the same selection.
- **Asset class** (user decision, #41): positions are split by their instrument's allocation
  weights; instruments without one count as `other` (as in the planner); cash counts as `cash`.
  Manual accounts: cash wrapper is `cash`, property is `property`, and every other manual
  account is `unclassified` ("Not broken down"). No per-account mix was added.
- **Property** is left out of the allocation by default (`include_property=false`); the response
  says how much was left out. The app has an "Include property" switch, off by default. The
  merged holdings table lists whatever is selected, property included.
- **Owner:** jointly held accounts are their own `joint` slice, matching the Owner filter (not
  split between people as the planner does). **Provider:** `none` for accounts without one.
- **Currency** is the exposure currency: an instrument's quote currency (GBX counts as GBP),
  cash's own currency, a manual account's currency.
- **Guessed splits:** the value in instruments whose asset-class split was guessed (ADR 0009) is
  reported (`guessed_base`) and flagged per holding.
- **Merged holdings:** one row per instrument (total quantity, the instrument's price, value,
  book cost, gain, and each account's share), one row per cash currency, and one row per manual
  account with its latest valuation.
- **Shares** are fractions of the selection's total, rounded to 6 places; negative slices (an
  overdrawn cash balance) are listed but not drawn in the donut.
- **API:** `GET /api/portfolio/allocation?account_id=…&include_property=…` and
  `GET /api/portfolio/holdings?account_id=…`.

## Consequences

- Workplace pensions dominate "Not broken down" until a per-account mix exists; adding one later
  would also let the planner use it.
- Each request replays the selected accounts' ledgers (like the summary); the outstanding
  pot-caching item in AGENTS.md would help here too.
