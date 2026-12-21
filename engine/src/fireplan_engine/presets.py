"""Market presets (decision 44; see docs/assumptions.md). Hand-set, cited, awaiting sign-off.

Each preset gives a **geometric** real annual return and a volatility per asset class. The
arithmetic mean fed to the simulation is derived from the geometric one and the covariance
matrix: `mu = log(1 + g) + sigma^2 / 2` with log variance `sigma^2 = log(1 + vol^2 / (1+g)^2)`.
"""

from __future__ import annotations

from collections.abc import Mapping

from fireplan_engine.model import (
    ASSET_CLASSES,
    AssetClassReturn,
    MarketAssumptions,
    PlanError,
)

PRESET_NAMES = ("cautious", "average", "optimistic")

# Asset classes x (cautious, average, optimistic) geometric real returns.
_GEOMETRIC: dict[str, tuple[float, float, float]] = {
    "uk_equity": (0.0375, 0.0475, 0.0575),
    "global_equity": (0.0400, 0.0500, 0.0600),
    "em_equity": (0.0425, 0.0525, 0.0625),
    "uk_gilts": (0.0100, 0.0200, 0.0300),
    "uk_index_linked_gilts": (0.0075, 0.0175, 0.0275),
    "global_bonds": (0.0100, 0.0200, 0.0300),
    "corporate_bonds": (0.0125, 0.0225, 0.0325),
    "cash": (-0.0025, 0.0075, 0.0175),
    "property": (0.0200, 0.0300, 0.0400),
    "commodities": (-0.0100, 0.0000, 0.0100),
    "other": (0.0200, 0.0300, 0.0400),
}

_VOLATILITY: dict[str, float] = {
    "uk_equity": 0.17,
    "global_equity": 0.16,
    "em_equity": 0.22,
    "uk_gilts": 0.08,
    "uk_index_linked_gilts": 0.07,
    "global_bonds": 0.07,
    "corporate_bonds": 0.08,
    "cash": 0.01,
    "property": 0.15,
    "commodities": 0.20,
    "other": 0.12,
}

# One matrix for all presets, in ASSET_CLASSES order (verified positive definite in tests).
# Equities vs gilts / index-linked gilts / global bonds use +0.15 rather than ~0: stock-bond
# correlation has recently been positive and unstable, and assuming less diversification is the
# cautious choice (signed off 2026-12-21, docs/assumptions.md §4).
EQUITY_BOND_CORRELATION = 0.15
_E = EQUITY_BOND_CORRELATION
_CORRELATION: tuple[tuple[float, ...], ...] = (
    (1.00, 0.80, 0.60, _E, _E, _E, 0.20, 0.00, 0.65, 0.15, 0.85),
    (0.80, 1.00, 0.70, _E, _E, _E, 0.15, 0.00, 0.55, 0.10, 0.90),
    (0.60, 0.70, 1.00, _E, _E, _E, 0.10, -0.05, 0.40, 0.20, 0.65),
    (_E, _E, _E, 1.00, 0.85, 0.75, 0.70, 0.10, 0.20, -0.15, _E),
    (_E, _E, _E, 0.85, 1.00, 0.70, 0.65, 0.05, 0.15, 0.00, _E),
    (_E, _E, _E, 0.75, 0.70, 1.00, 0.75, 0.20, 0.15, -0.10, _E),
    (0.20, 0.15, 0.10, 0.70, 0.65, 0.75, 1.00, 0.20, 0.25, 0.00, 0.15),
    (0.00, 0.00, -0.05, 0.10, 0.05, 0.20, 0.20, 1.00, 0.00, 0.00, 0.00),
    (0.65, 0.55, 0.40, 0.20, 0.15, 0.15, 0.25, 0.00, 1.00, 0.15, 0.55),
    (0.15, 0.10, 0.20, -0.15, 0.00, -0.10, 0.00, 0.00, 0.15, 1.00, 0.15),
    (0.85, 0.90, 0.65, _E, _E, _E, 0.15, 0.00, 0.55, 0.15, 1.00),
)

DEGREES_OF_FREEDOM = 5.0


def arithmetic_mean(geometric: float, volatility: float) -> float:
    """Arithmetic mean of simple annual returns giving geometric growth `geometric`."""
    g = 1.0 + geometric
    log_var = volatility * volatility / (g * g)
    return g * float(_exp(log_var / 2.0)) - 1.0


def _exp(x: float) -> float:
    import math

    return math.exp(x)


def preset_geometric(name: str) -> Mapping[str, float]:
    if name not in PRESET_NAMES:
        raise PlanError(f"unknown preset {name!r}")
    idx = PRESET_NAMES.index(name)
    return {cls: _GEOMETRIC[cls][idx] for cls in ASSET_CLASSES}


def preset_volatility() -> Mapping[str, float]:
    return dict(_VOLATILITY)


def presets() -> dict[str, MarketAssumptions]:
    return {name: build_market(name) for name in PRESET_NAMES}


def build_market(name: str) -> MarketAssumptions:
    geo = preset_geometric(name)
    returns = {
        cls: AssetClassReturn(
            mean=arithmetic_mean(geo[cls], _VOLATILITY[cls]),
            volatility=_VOLATILITY[cls],
            geometric=geo[cls],
        )
        for cls in ASSET_CLASSES
    }
    return MarketAssumptions(
        name=name,
        returns=returns,
        correlation=_CORRELATION,
        degrees_of_freedom=DEGREES_OF_FREEDOM,
    )
