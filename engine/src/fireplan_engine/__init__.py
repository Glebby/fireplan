"""fireplan retirement simulation engine.

Pure package: no web framework, no database, no I/O (see docs/adr/0003-pure-engine-package.md).
"""

from fireplan_engine.jurisdiction import UK, Jurisdiction
from fireplan_engine.model import (
    ASSET_CLASSES,
    Anchor,
    AnchorKind,
    AssetClassReturn,
    CareBump,
    Frequency,
    GlidePath,
    MarketAssumptions,
    Person,
    PlanError,
    PlanInput,
    PlanSettings,
    Pot,
    PotWrapper,
    SpendingMode,
    SpendingPhase,
    SpendingProfile,
    Stream,
    StreamKind,
    Survivor,
    TaxFreeCash,
    TaxRegion,
)
from fireplan_engine.performance import Returns, period_returns
from fireplan_engine.presets import PRESET_NAMES, build_market, preset_geometric, presets
from fireplan_engine.results import (
    Evaluation,
    FanChart,
    FanSeries,
    IncomeYear,
    Sensitivity,
    SolveResult,
    YearPoint,
)
from fireplan_engine.returns import PathDraws, draw_paths
from fireplan_engine.simulate import Engine, evaluate, run, warm_up
from fireplan_engine.solver import PlanSolver, solve

__version__ = "0.1.0"

__all__ = [
    "ASSET_CLASSES",
    "PRESET_NAMES",
    "UK",
    "Anchor",
    "AnchorKind",
    "AssetClassReturn",
    "CareBump",
    "Engine",
    "Evaluation",
    "FanChart",
    "FanSeries",
    "Frequency",
    "GlidePath",
    "IncomeYear",
    "Jurisdiction",
    "MarketAssumptions",
    "PathDraws",
    "Person",
    "PlanError",
    "PlanInput",
    "PlanSettings",
    "PlanSolver",
    "Pot",
    "PotWrapper",
    "Returns",
    "Sensitivity",
    "SolveResult",
    "SpendingMode",
    "SpendingPhase",
    "SpendingProfile",
    "Stream",
    "StreamKind",
    "Survivor",
    "TaxFreeCash",
    "TaxRegion",
    "YearPoint",
    "__version__",
    "build_market",
    "draw_paths",
    "evaluate",
    "period_returns",
    "preset_geometric",
    "presets",
    "run",
    "solve",
    "warm_up",
]
