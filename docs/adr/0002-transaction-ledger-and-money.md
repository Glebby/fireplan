# ADR 0002 — Transaction ledger and money representation

**Status:** accepted · 2026-12

## Decision
- Holdings, cost basis, performance and valuations are **derived** from an immutable-ish transaction
  ledger. Starting balances are synthetic `opening_position` transactions.
- Manual valuation accounts (workplace pensions, cash, property) store dated valuations instead.
- Money and quantities are `NUMERIC(20,6)` in Postgres, `decimal.Decimal` in Python, and **strings**
  in JSON. Transactions keep their original currency; GBX is a distinct currency code.
- Floats (float64) are allowed **only** inside the simulation engine.
- Derived daily valuations are materialised and recomputed when transactions, prices or FX change.

## Consequences
- Dedupe hashes are stable; totals don't drift by pennies.
- Frontend must treat money as strings and format with a decimal-aware formatter.
