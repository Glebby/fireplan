# ADR 0003 — Simulation engine as a pure Python package

**Status:** accepted · 2026-12

## Decision
- `fireplan_engine` lives in `/engine` as its own uv package with **no** FastAPI, SQLAlchemy or I/O.
- Input: a fully-resolved `PlanInput` (pots, allocations, streams, assumptions, jurisdiction rules).
  Output: results (paths summary, solver answers, sensitivities).
- The backend builds `PlanInput` from the database and runs solves in a worker thread
  (`anyio.to_thread`, concurrency limit ~2; newer slider requests supersede stale ones).
- Jurisdiction-specific rules live behind a `Jurisdiction` interface; only `UK` is implemented in v1.

## Consequences
- The engine is testable in isolation (golden, property and snapshot tests), usable from notebooks and
  a CLI, and is the single implementation the v2 AI assistant will call.
