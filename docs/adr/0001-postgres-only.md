# ADR 0001 — Postgres as the only datastore

**Status:** accepted · 2026-12

## Context
fireplan is self-hosted by a single household. Every extra service is another container each
self-hoster must run, back up and upgrade. Data is strongly relational (household → person → account →
transaction → instrument → price/FX) and needs multi-row transactions and exact decimals.

## Decision
- Postgres is the only datastore.
- Job queue: **Procrastinate** (Postgres-backed).
- Semi-structured data (raw broker rows, scenario parameters, assumption sets): **JSONB**.
- Raw import files: **bytea**, so a single `pg_dump` is a complete backup.
- Caching: in-process LRU behind a small interface.
- Time series (prices, FX, daily valuations): plain tables with composite indexes.

## Consequences
- No Redis, Mongo or TimescaleDB. Redis can be introduced behind the cache interface if fireplan ever
  becomes multi-tenant with horizontally scaled backends.
