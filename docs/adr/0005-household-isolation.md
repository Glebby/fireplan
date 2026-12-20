# ADR 0005 — Household data isolation

**Status:** accepted · 2026-12

## Decision
- Every household-owned table carries `household_id`.
- All data access for household-owned entities goes through **repository classes constructed with the
  caller's household id**; they always add the household filter. Route handlers never query those tables
  directly.
- Tests create two households and assert that one cannot read or modify the other's data.
- Postgres row-level security is deferred until (if ever) fireplan becomes multi-tenant.
