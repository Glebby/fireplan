"""Planner integration: live portfolio -> engine pots, scenario params -> engine plan, solves.

The engine (`fireplan_engine`) is pure and float-based; this package is the boundary where
`Decimal` portfolio values become floats and engine floats become rounded decimals (ADR 0007).
"""
