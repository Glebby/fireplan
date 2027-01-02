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
- **Flow timing:** a flow counts at the start of its day. The day's return is
  `V[t] / (V[t-1] + F[t]) - 1`, and days whose opening capital is below 1 unit of the base
  currency are skipped (nothing invested; also stops dust left after a full withdrawal from
  blowing up the chain).
- **TWR:** daily returns chain-linked.
- **MWR:** XIRR over the opening value (paid in on the base day), every flow (on the previous
  day's close), and the closing value; bisection on `log(1 + r)` for r in (−99.9999 %, 10⁸ %).
  Null when the flows don't change sign or there's no root in range.
- **Periods:** YTD (from 31 December), 1, 3 and 5 years back from the last valued day (29 February
  falls back to the 28th), and since inception (from a zero value the day before the first
  valuation). A period appears only if the history covers its base day. Periods over 366 days
  are **annualised**; shorter ones report the return over the period, because annualising a few
  weeks' return gives meaningless numbers. The response says which (`annualised`).
- **Estimated values:** a period is flagged `estimated` if any of its days used a fallback value
  (trade price, book cost, missing FX); the rates are still given.
- **API:** `GET /api/portfolio/returns?account_id=…` (all accounts by default).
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
