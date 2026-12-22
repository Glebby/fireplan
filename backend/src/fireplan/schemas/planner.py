"""API models for the planner (M3): scenarios, pots and solves (ADR 0007).

All non-integer quantities travel as decimal strings: money in today's pounds, rates and
ratios as fractions (`"0.025"` = 2.5 %). Ages are whole months unless named `_years`.
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fireplan_engine import (
    AnchorKind,
    Frequency,
    PotWrapper,
    SpendingMode,
    StreamKind,
    TaxFreeCash,
)
from pydantic import Field, StringConstraints, field_validator, model_validator

from fireplan.models import AssetClass
from fireplan.schemas.portfolio import AllocationIn, AllocationOut, _check_allocation
from fireplan.schemas.types import ApiModel, DecimalOut, DecimalStr, Name

StreamId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Channel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]

D = Decimal


class MarketPreset(enum.StrEnum):
    CAUTIOUS = "cautious"
    AVERAGE = "average"
    OPTIMISTIC = "optimistic"


class SolveMode(enum.StrEnum):
    SPEND = "spend"  # Mode A: retirement age -> sustainable spend
    AGE = "age"  # Mode B: spend -> earliest retirement age


class SolveQuality(enum.StrEnum):
    DRAFT = "draft"  # 2,000 paths, while a slider is dragged
    FULL = "full"  # 10,000 paths, on release


def _between(value: Decimal, lo: Decimal, hi: Decimal, what: str) -> Decimal:
    if not lo <= value <= hi:
        raise ValueError(f"{what} must be between {lo} and {hi}")
    return value


# --- scenario parameters ------------------------------------------------------------------


class AnchorIn(ApiModel):
    """A point in time: a date, a person's age, retirement, State Pension age or pension access."""

    kind: AnchorKind
    on: date | None = None
    person_id: uuid.UUID | None = Field(
        default=None, description="Whose age/retirement; defaults to the primary person."
    )
    years: int = Field(default=0, ge=0, le=120)
    months: int = Field(default=0, ge=0, le=11)

    @model_validator(mode="after")
    def _check(self) -> AnchorIn:
        if self.kind is AnchorKind.DATE and self.on is None:
            raise ValueError("a date anchor needs `on`")
        return self


class StreamIn(ApiModel):
    """A cash flow: income, contribution or one-off (decision 19)."""

    id: StreamId = Field(default_factory=lambda: str(uuid.uuid4()))
    name: Name
    kind: StreamKind
    amount: DecimalStr = Field(
        description="Real amount per `frequency`. One-offs may be negative (an outflow)."
    )
    frequency: Frequency = Frequency.MONTHLY
    person_id: uuid.UUID | None = Field(
        default=None, description="Whose income (taxed on them); defaults to the primary."
    )
    start: AnchorIn | None = None
    end: AnchorIn | None = None
    real_growth: DecimalStr = Field(default=D(0), description="Annual growth above CPI.")
    taxable: bool = True
    target_wrapper: PotWrapper | None = Field(
        default=None,
        description="Contributions and one-off inflows: the pot (of `person_id`) they go to.",
    )
    survivor_fraction: DecimalStr = Field(
        default=D(0), description="Share that continues after this person's death."
    )

    @model_validator(mode="after")
    def _check(self) -> StreamIn:
        if self.kind is not StreamKind.ONE_OFF and self.amount < 0:
            raise ValueError("amount must not be negative")
        if self.kind is StreamKind.CONTRIBUTION and self.target_wrapper is None:
            raise ValueError("a contribution needs a target pot")
        if self.kind is StreamKind.ONE_OFF:
            self.frequency = Frequency.ONCE
        _between(self.real_growth, D("-0.1"), D("0.1"), "real growth")
        _between(self.survivor_fraction, D(0), D(1), "survivor fraction")
        return self


class SpendingPhaseIn(ApiModel):
    from_age_years: int = Field(ge=0, le=120)
    ratio: DecimalStr

    @field_validator("ratio")
    @classmethod
    def _ratio(cls, v: Decimal) -> Decimal:
        return _between(v, D(0), D(3), "phase ratio")


class CareBumpIn(ApiModel):
    from_age_years: int = Field(ge=50, le=120)
    years: int = Field(ge=1, le=30)
    extra_ratio: DecimalStr

    @field_validator("extra_ratio")
    @classmethod
    def _ratio(cls, v: Decimal) -> Decimal:
        return _between(v, D(0), D(3), "care extra ratio")


def _default_phases() -> list[SpendingPhaseIn]:
    return [
        SpendingPhaseIn(from_age_years=0, ratio=D(1)),
        SpendingPhaseIn(from_age_years=75, ratio=D("0.8")),
        SpendingPhaseIn(from_age_years=85, ratio=D("0.7")),
    ]


class SpendingIn(ApiModel):
    """Net monthly spending profile as ratios of the headline (go-go) level."""

    mode: SpendingMode = SpendingMode.PHASES
    phases: list[SpendingPhaseIn] = Field(default_factory=_default_phases, max_length=8)
    decline_rate: DecimalStr = D(0)
    care: CareBumpIn | None = None
    essential_monthly: DecimalStr = D(0)
    survivor_ratio: DecimalStr = D("0.7")

    @model_validator(mode="after")
    def _check(self) -> SpendingIn:
        if self.mode is SpendingMode.PHASES:
            if not self.phases or self.phases[0].ratio != 1:
                raise ValueError("the first spending phase must have ratio 1")
            ages = [p.from_age_years for p in self.phases]
            if ages != sorted(ages) or len(set(ages)) != len(ages):
                raise ValueError("spending phases must have increasing ages")
        _between(self.decline_rate, D(0), D("0.2"), "decline rate")
        _between(self.essential_monthly, D(0), D(1_000_000), "essential spending")
        _between(self.survivor_ratio, D(0), D("1.5"), "survivor spending ratio")
        return self


class GlidePathIn(ApiModel):
    target: list[AllocationIn]
    start_years_from_retirement: int = Field(default=-10, ge=-40, le=40)
    end_years_from_retirement: int = Field(default=0, ge=-40, le=40)

    _alloc = field_validator("target")(_check_allocation)

    @model_validator(mode="after")
    def _check(self) -> GlidePathIn:
        if self.end_years_from_retirement < self.start_years_from_retirement:
            raise ValueError("the glide path must end after it starts")
        return self


class SurvivorIn(ApiModel):
    person_id: uuid.UUID = Field(description="The person who dies first in this scenario.")
    death_age_years: int = Field(ge=40, le=110)


def _default_allocation() -> list[AllocationIn]:
    # An assumption shown in the UI: manual pension accounts rarely report their holdings.
    return [
        AllocationIn(asset_class=AssetClass.GLOBAL_EQUITY, weight=D("0.8")),
        AllocationIn(asset_class=AssetClass.GLOBAL_BONDS, weight=D("0.2")),
    ]


class ScenarioParams(ApiModel):
    """Everything a solve needs besides the people and the pots."""

    market_preset: MarketPreset = MarketPreset.AVERAGE
    success_target: DecimalStr = D("0.9")
    legacy_floor: DecimalStr = D(0)
    horizon_age_years: int = Field(default=95, ge=70, le=110)
    max_retirement_age_years: int = Field(default=75, ge=40, le=90)
    cpi: DecimalStr = D("0.025")
    fee_rate: DecimalStr = Field(
        # 0.25 % platform + 0.15 % fund OCF (docs/assumptions.md §5).
        default=D("0.004"),
        description="Annual platform fee + fund OCF applied to every non-cash pot.",
    )
    tax_free_cash: TaxFreeCash = TaxFreeCash.UFPLS
    linked_retirement: bool = Field(
        default=False, description="The other person retires in the same month as the primary."
    )
    partner_retirement_age_months: int | None = Field(
        default=None, ge=0, le=1200, description="The other person's retirement age, if working."
    )
    spending: SpendingIn = Field(default_factory=SpendingIn)
    streams: list[StreamIn] = Field(default_factory=list, max_length=60)
    glide_path: GlidePathIn | None = None
    survivor: SurvivorIn | None = None
    unpriced_allocation: list[AllocationIn] = Field(
        default_factory=_default_allocation,
        description="Asset mix assumed for manual accounts (no holdings, e.g. workplace pensions).",
    )
    # The sliders' last positions, so a saved scenario reopens where it was left.
    retirement_age_months: int = Field(default=65 * 12, ge=0, le=1200)
    monthly_spend: DecimalStr = D(2500)

    _alloc = field_validator("unpriced_allocation")(_check_allocation)

    @model_validator(mode="after")
    def _check(self) -> ScenarioParams:
        _between(self.success_target, D("0.5"), D("0.99"), "success target")
        _between(self.legacy_floor, D(0), D(100_000_000), "legacy floor")
        _between(self.cpi, D(0), D("0.1"), "CPI")
        _between(self.fee_rate, D(0), D("0.03"), "fee rate")
        _between(self.monthly_spend, D(0), D(1_000_000), "monthly spend")
        ids = [s.id for s in self.streams]
        if len(set(ids)) != len(ids):
            raise ValueError("stream ids must be unique")
        return self


# --- scenarios ----------------------------------------------------------------------------


class ScenarioCreate(ApiModel):
    name: Name
    params: ScenarioParams = Field(default_factory=ScenarioParams)
    is_default: bool = False


class ScenarioUpdate(ApiModel):
    name: Name | None = None
    params: ScenarioParams | None = None
    is_default: Literal[True] | None = Field(
        default=None, description="Make this the default scenario (unset by choosing another)."
    )


class PotOut(ApiModel):
    """Liquid assets of one person in one tax wrapper, as the planner sees them."""

    owner_person_id: uuid.UUID
    wrapper: PotWrapper
    value: DecimalOut
    cost_basis: DecimalOut | None = None
    allocation: list[AllocationOut]
    account_ids: list[uuid.UUID]
    estimated: bool = Field(description="Some value is a book-cost or missing-price estimate.")
    allocation_guessed: bool = Field(
        default=False,
        description="Holds an instrument whose asset-class split was guessed from its name.",
    )


class ScenarioOut(ApiModel):
    id: uuid.UUID
    name: str
    is_default: bool
    params: ScenarioParams
    pinned: bool
    snapshot_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --- solves -------------------------------------------------------------------------------


class SolveRequest(ApiModel):
    scenario_id: uuid.UUID
    params: ScenarioParams | None = Field(
        default=None, description="Unsaved edits to use instead of the scenario's saved params."
    )
    mode: SolveMode
    retirement_age_months: int | None = Field(
        default=None, ge=0, le=1200, description="Mode `spend`: the primary's retirement age."
    )
    monthly_spend: DecimalStr | None = Field(
        default=None, description="Mode `age`: net monthly spend in today's money."
    )
    quality: SolveQuality = SolveQuality.FULL
    sensitivities: bool = True
    channel: Channel | None = Field(
        default=None,
        description=(
            "Requests on the same channel supersede each other: a queued solve that is no "
            "longer the latest one on its channel is answered with 409 instead of being run."
        ),
    )

    @model_validator(mode="after")
    def _check(self) -> SolveRequest:
        if self.mode is SolveMode.SPEND and self.retirement_age_months is None:
            raise ValueError("mode `spend` needs retirement_age_months")
        if self.mode is SolveMode.AGE:
            if self.monthly_spend is None:
                raise ValueError("mode `age` needs monthly_spend")
            _between(self.monthly_spend, D(0), D(1_000_000), "monthly spend")
        return self


class FanPointOut(ApiModel):
    tax_year: int
    age_years: DecimalOut
    p10: DecimalOut
    p50: DecimalOut
    p90: DecimalOut


class IncomeRowOut(ApiModel):
    """Annual flows of the deterministic projection at the solved plan (today's money)."""

    tax_year: int
    age_years: DecimalOut
    net_stream_income: DecimalOut
    taxable_stream_income: DecimalOut
    pension_drawdown: DecimalOut
    gia_drawdown: DecimalOut
    cash_drawdown: DecimalOut
    isa_drawdown: DecimalOut
    lisa_drawdown: DecimalOut
    tax_free_cash: DecimalOut
    contributions: DecimalOut
    one_off_inflows: DecimalOut
    spending: DecimalOut
    tax: DecimalOut


class EvaluationOut(ApiModel):
    success_rate: DecimalOut
    essentials_success_rate: DecimalOut | None
    median_legacy: DecimalOut
    p10_legacy: DecimalOut
    mean_legacy: DecimalOut
    deterministic_legacy: DecimalOut
    depletion_p50_age_years: DecimalOut | None
    fan: list[FanPointOut]
    income: list[IncomeRowOut]
    n_paths: int


class SensitivityOut(ApiModel):
    label: str
    monthly_spend: DecimalOut | None
    retirement_age_months: int | None
    success_rate: DecimalOut | None


class AssumptionsOut(ApiModel):
    market_preset: MarketPreset
    cpi: DecimalOut
    success_target: DecimalOut
    legacy_floor: DecimalOut
    horizon_age_years: int
    n_paths: int
    seed: int
    start: date
    survivor: bool
    glide_path: bool
    pinned_snapshot_at: datetime | None


class SolveOut(ApiModel):
    mode: SolveMode
    feasible: bool
    monthly_spend: DecimalOut | None
    retirement_age_months: int | None
    success_rate: DecimalOut | None
    target: DecimalOut
    deterministic_monthly_spend: DecimalOut | None
    deterministic_retirement_age_months: int | None
    best_success_rate: DecimalOut | None
    best_retirement_age_months: int | None
    sensitivities: list[SensitivityOut]
    evaluation: EvaluationOut | None
    notes: list[str]
    assumptions: AssumptionsOut
    pots: list[PotOut]
    elapsed_ms: int


class AssetClassAssumptionOut(ApiModel):
    asset_class: str
    geometric: DecimalOut = Field(description="Compound real return per year.")
    mean: DecimalOut = Field(description="Arithmetic mean real return (used by the simulation).")
    volatility: DecimalOut


class MarketPresetOut(ApiModel):
    name: MarketPreset
    asset_classes: list[AssetClassAssumptionOut]
    degrees_of_freedom: DecimalOut


__all__ = [
    "AnchorIn",
    "AssetClassAssumptionOut",
    "AssumptionsOut",
    "CareBumpIn",
    "EvaluationOut",
    "FanPointOut",
    "GlidePathIn",
    "IncomeRowOut",
    "MarketPreset",
    "MarketPresetOut",
    "PotOut",
    "ScenarioCreate",
    "ScenarioOut",
    "ScenarioParams",
    "ScenarioUpdate",
    "SensitivityOut",
    "SolveMode",
    "SolveOut",
    "SolveQuality",
    "SolveRequest",
    "SpendingIn",
    "SpendingPhaseIn",
    "StreamIn",
    "SurvivorIn",
]
