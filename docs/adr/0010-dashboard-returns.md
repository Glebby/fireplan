# ADR 0010 — Dashboard returns (TWR and XIRR)

**Status:** accepted · 2027-01 (M5; issue #40)

## Context

The dashboard shows value over time (contributions vs growth) and time- and money-weighted
returns for any selection of accounts (spec §Dashboard). ADR 0002 allows floats only in the
engine, and XIRR needs an iterative root-find that would be slow in `Decimal` over years of daily
flows.

## Decision

- **Where:** the maths lives in the pure engine (`fireplan_engine/performance.py`, float64). The
  backend (`fireplan/portfolio/performance.py`) builds the daily series in `Decimal`, passes
  floats to the engine, and rounds the rates to 6 places (`DecimalOut`). Money figures in the
  response (start and end values, net flows, gain) stay `Decimal`.
- **Source:** the materialised `daily_valuations`, summed over the selected accounts. A day's
  external flow is the change in summed `net_contributions`, so what counts as a flow is exactly
  what ADR 0006/0008 count as a contribution: deposits, withdrawals, transfers, opening positions,
  cash adjustments and, before an account's cash is tracked, trades. Dividends, interest and fees
  are growth. Transfers between two selected accounts cancel out; a transfer out of the selection
  is a withdrawal. Manual accounts count their first valuation as a contribution and every later
  change as growth (as in `manual_series`).
- **Flow timing:** the day's net flow counts at the **start** of the day when money comes in
  and at the **end** when it goes out: `(V[t] − out[t]) / (V[t−1] + in[t]) − 1`. A full exit is
  then measured against the previous close (selling everything on a −0.5 % day is −0.5 %, not
  −100 %).
- **Skipped and bridged days:** days whose opening capital is below 1 unit of the base currency
  or 0.1 % of the highest value so far are skipped: nothing, or only dust, was invested (this
  stops dust plus a dividend, or a £1 placeholder valuation, from blowing up the chain). When
  material new money (at least 1 unit and 10× what's left) comes in while the selection is
  effectively out (below that 0.1 %), the scale resets, so a small re-funding after an exit
  counts; growth on dust, or pennies added to it, doesn't. An *estimated*
  day valued at exactly 0 without money leaving is a data gap (e.g. no exchange rate yet) and is
  bridged: the next valued day links to the last one. An unestimated 0 is a real loss. Manual accounts count their first value
  that converts to the base currency as the opening contribution, so a rate arriving isn't growth.
- **Negative values** (an overdrawn account) make the TWR undefined: null.
- **TWR:** daily returns chain-linked.
- **MWR:** XIRR over the opening value (paid in on the base day), money in (on the previous
  day's close), money out (on its own day's close) and the closing value; bisection on
  `log(1 + r)` for r in (−99.9999 %, 10⁸ %). Null when the flows don't change sign or there's no
  root in range.
- Rates that aren't finite or exceed 10⁶ (100,000,000 %) either way are reported as null.
- **Periods:** YTD (from 31 December), 1, 3 and 5 years back from the last valued day (29 February
  falls back to the 28th), and since inception (from a zero value the day before the first
  valuation). A period appears only if the history covers its base day. Periods over 366 days
  are **annualised**; shorter ones report the return over the period, because annualising a few
  weeks' return gives meaningless numbers. The response says which (`annualised`).
- **Estimated values:** a period is flagged `estimated` if any of its days used a fallback value
  (trade price, book cost, missing FX); the rates are still given.
- **API:** `GET /api/portfolio/returns?account_id=…` (all accounts by default). Both it and
  `/portfolio/series` sum the rows per day in SQL.
  The value-over-time chart uses the existing `GET /api/portfolio/series`; the app thins it to
  at most a few hundred points for drawing.
- **Selection:** the app turns its filter (owner, wrapper, provider, tags, accounts) into an
  explicit list of account ids. Within one grouping the choices are alternatives (OR); across
  groupings they all apply (AND).
- **Charts:** `react-native-gifted-charts` on `react-native-svg` (works on web and native, no
  Skia). Chart coordinates are the only floats in the app; labels use the decimal formatter.

## Consequences

- Returns are only as good as the flows: trades-only exports without dividends or fees show less
  growth than the broker does (ADR 0008).
- Returns follow the materialised table, so they update after the background revalue, like the
  series.
