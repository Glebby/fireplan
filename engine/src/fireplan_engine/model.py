"""Engine input model: a fully-resolved plan (ADR 0003, ADR 0007).

Every amount is in **real** terms: today's money in the household's base currency, as plain
floats. The engine never sees the ledger; the backend aggregates accounts into pots.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date

ASSET_CLASSES: tuple[str, ...] = (
    "uk_equity",
    "global_equity",
    "em_equity",
    "uk_gilts",
    "uk_index_linked_gilts",
    "global_bonds",
    "corporate_bonds",
    "cash",
    "property",
    "commodities",
    "other",
)
"""Asset classes, in the order used by market assumptions (matches the backend's enum)."""


class PlanError(ValueError):
    """The plan input is inconsistent (unknown ids, bad weights, ...)."""


class TaxRegion(enum.StrEnum):
    RUK = "ruk"
    SCOTLAND = "scotland"


class PotWrapper(enum.StrEnum):
    """Tax treatment of a pot. SIPPs and workplace DC pensions are both `pension`."""

    CASH = "cash"
    GIA = "gia"
    ISA = "isa"
    LISA = "lisa"
    PENSION = "pension"


class StreamKind(enum.StrEnum):
    EMPLOYMENT = "employment"  # salary: taxable, employee NI below State Pension age
    STATE_PENSION = "state_pension"
    DB_PENSION = "db_pension"
    ANNUITY = "annuity"
    RENTAL = "rental"
    OTHER_INCOME = "other_income"
    ONE_OFF = "one_off"  # signed: inflow to a pot, or an outflow funded like spending
    CONTRIBUTION = "contribution"  # into a pot, funded from outside the plan (e.g. salary)


INCOME_KINDS = frozenset(
    {
        StreamKind.EMPLOYMENT,
        StreamKind.STATE_PENSION,
        StreamKind.DB_PENSION,
        StreamKind.ANNUITY,
        StreamKind.RENTAL,
        StreamKind.OTHER_INCOME,
    }
)


class Frequency(enum.StrEnum):
    MONTHLY = "monthly"
    ANNUAL = "annual"  # paid evenly across the months of the year
    ONCE = "once"


class AnchorKind(enum.StrEnum):
    DATE = "date"
    AGE = "age"  # person reaches `years` + `months`
    RETIREMENT = "retirement"  # the person's retirement (the primary's is solved for)
    STATE_PENSION_AGE = "state_pension_age"
    PENSION_ACCESS = "pension_access"


@dataclass(frozen=True, slots=True)
class Anchor:
    """A point in time, possibly relative to a person. Resolved to a month by the engine."""

    kind: AnchorKind
    on: date | None = None
    person_id: str | None = None
    years: int = 0
    months: int = 0

    @staticmethod
    def at(on: date) -> Anchor:
        return Anchor(AnchorKind.DATE, on=on)

    @staticmethod
    def age(person_id: str, years: int, months: int = 0) -> Anchor:
        return Anchor(AnchorKind.AGE, person_id=person_id, years=years, months=months)

    @staticmethod
    def retirement(person_id: str) -> Anchor:
        return Anchor(AnchorKind.RETIREMENT, person_id=person_id)


@dataclass(frozen=True, slots=True)
class Person:
    id: str
    birth_date: date
    tax_region: TaxRegion = TaxRegion.RUK
    # Retirement of people other than the primary, as an age. The primary's is solved for or given
    # per evaluation. None = already retired / not working.
    retirement_age_months: int | None = None


@dataclass(frozen=True, slots=True)
class Pot:
    """Liquid assets of one owner in one wrapper (accounts aggregated by the backend)."""

    id: str
    owner_id: str
    wrapper: PotWrapper
    value: float
    # Asset-class weights (sum to 1). Empty = all cash.
    allocation: Mapping[str, float] = field(default_factory=dict)
    # GIA only: book cost, for capital gains tax. Defaults to the value (no gain).
    cost_basis: float | None = None
    # Annual platform fee + fund OCF, as a fraction (0.004 = 0.4 %).
    fee_rate: float = 0.0


@dataclass(frozen=True, slots=True)
class Stream:
    """A cash flow: income, contribution or one-off (decision 19)."""

    id: str
    kind: StreamKind
    amount: float  # real, per `frequency` (or the one-off amount; signed for one-offs)
    frequency: Frequency = Frequency.MONTHLY
    person_id: str | None = None  # whose income (taxed on them); owner for survivor rules
    start: Anchor | None = None  # None = from now
    end: Anchor | None = None  # exclusive; None = for life (until the horizon)
    real_growth: float = 0.0  # annual, above CPI, compounded from today
    taxable: bool = True
    target_pot_id: str | None = None  # contributions and one-off inflows
    # Share that continues after the death of `person_id` in a survivor scenario (DB spouse
    # pension 0.5, annuity with a survivor option, ...).
    survivor_fraction: float = 0.0


@dataclass(frozen=True, slots=True)
class SpendingPhase:
    from_age_years: float  # primary person's age
    ratio: float  # relative to the headline (go-go) level


@dataclass(frozen=True, slots=True)
class CareBump:
    from_age_years: float
    years: float
    extra_ratio: float  # added to the phase ratio


class SpendingMode(enum.StrEnum):
    PHASES = "phases"
    DECLINE = "decline"


@dataclass(frozen=True, slots=True)
class SpendingProfile:
    """Net monthly spending, as ratios of the headline level (decisions 20, 27)."""

    mode: SpendingMode = SpendingMode.PHASES
    # Ordered by age; the first phase is the go-go level and must have ratio 1.
    phases: tuple[SpendingPhase, ...] = (
        SpendingPhase(0, 1.0),
        SpendingPhase(75, 0.8),
        SpendingPhase(85, 0.7),
    )
    decline_rate: float = 0.0  # DECLINE mode: real fall per year after retirement
    care: CareBump | None = None
    essential_monthly: float = 0.0  # absolute, real; reported, never scaled
    survivor_ratio: float = 0.7  # spending after the first death, survivor scenario only


@dataclass(frozen=True, slots=True)
class AssetClassReturn:
    mean: float  # arithmetic mean annual real return (fed to the simulation)
    volatility: float  # annual standard deviation
    geometric: float  # compound real return (deterministic projection)


@dataclass(frozen=True, slots=True)
class MarketAssumptions:
    name: str
    returns: Mapping[str, AssetClassReturn]  # every class in ASSET_CLASSES
    correlation: tuple[tuple[float, ...], ...]  # in ASSET_CLASSES order
    degrees_of_freedom: float = 5.0


@dataclass(frozen=True, slots=True)
class GlidePath:
    """Move every non-cash pot linearly from its own allocation to `target`."""

    target: Mapping[str, float]
    start_years_from_retirement: float = -10.0  # negative = before retirement
    end_years_from_retirement: float = 0.0


@dataclass(frozen=True, slots=True)
class Survivor:
    """Survivor scenario (decision 32): `person_id` dies at `death_age_years`."""

    person_id: str
    death_age_years: float


class TaxFreeCash(enum.StrEnum):
    UFPLS = "ufpls"  # 25 % of each withdrawal tax-free while the lump sum allowance lasts
    UPFRONT = "upfront"  # 25 % taken at retirement (or access, if later) into the GIA


@dataclass(frozen=True, slots=True)
class PlanSettings:
    success_target: float = 0.90
    legacy_floor: float = 0.0
    horizon_age_years: int = 95  # of the youngest person
    max_retirement_age_years: int = 75
    n_paths: int = 2000
    seed: int = 20261221
    cpi: float = 0.025  # erodes nominally frozen thresholds and allowances
    tax_free_cash: TaxFreeCash = TaxFreeCash.UFPLS
    # The other people retire in the same month as the primary.
    linked_retirement: bool = False


@dataclass(frozen=True, slots=True)
class PlanInput:
    start: date  # first day of the first simulated month
    people: tuple[Person, ...]
    primary_person_id: str
    pots: tuple[Pot, ...]
    streams: tuple[Stream, ...]
    spending: SpendingProfile
    market: MarketAssumptions
    settings: PlanSettings = PlanSettings()
    glide_path: GlidePath | None = None
    survivor: Survivor | None = None

    def person(self, person_id: str) -> Person:
        for p in self.people:
            if p.id == person_id:
                return p
        raise PlanError(f"unknown person {person_id!r}")

    def validate(self) -> None:
        """Raise `PlanError` on inconsistent input. Called by the solvers."""
        if not self.people:
            raise PlanError("a plan needs at least one person")
        ids = [p.id for p in self.people]
        if len(set(ids)) != len(ids):
            raise PlanError("duplicate person ids")
        self.person(self.primary_person_id)
        pot_ids = {p.id for p in self.pots}
        if len(pot_ids) != len(self.pots):
            raise PlanError("duplicate pot ids")
        seen: set[tuple[str, PotWrapper]] = set()
        for pot in self.pots:
            self.person(pot.owner_id)
            key = (pot.owner_id, pot.wrapper)
            if key in seen:
                raise PlanError("pots must be unique per owner and wrapper")
            seen.add(key)
            if pot.value < 0:
                raise PlanError("pot values can't be negative")
            _check_weights(pot.allocation, f"pot {pot.id}")
        for s in self.streams:
            if s.person_id is not None:
                self.person(s.person_id)
            if s.target_pot_id is not None and s.target_pot_id not in pot_ids:
                raise PlanError(f"stream {s.id}: unknown target pot")
            if s.kind == StreamKind.CONTRIBUTION and s.target_pot_id is None:
                raise PlanError(f"stream {s.id}: a contribution needs a target pot")
            if not 0 <= s.survivor_fraction <= 1:
                raise PlanError(f"stream {s.id}: survivor fraction must be within 0..1")
            for a in (s.start, s.end):
                if a is not None and a.person_id is not None:
                    self.person(a.person_id)
        sp = self.spending
        if sp.mode == SpendingMode.PHASES:
            if not sp.phases or sp.phases[0].ratio != 1.0:
                raise PlanError("the first spending phase must have ratio 1")
            ages = [ph.from_age_years for ph in sp.phases]
            if ages != sorted(ages):
                raise PlanError("spending phases must be ordered by age")
        missing = set(ASSET_CLASSES) - set(self.market.returns)
        if missing:
            raise PlanError(f"market assumptions lack {sorted(missing)}")
        n = len(ASSET_CLASSES)
        if len(self.market.correlation) != n or any(len(r) != n for r in self.market.correlation):
            raise PlanError("correlation matrix has the wrong shape")
        if self.market.degrees_of_freedom <= 2:
            raise PlanError("Student-t degrees of freedom must exceed 2")
        if self.glide_path is not None:
            _check_weights(self.glide_path.target, "glide path")
            if (
                self.glide_path.end_years_from_retirement
                < self.glide_path.start_years_from_retirement
            ):
                raise PlanError("glide path ends before it starts")
        if self.survivor is not None:
            self.person(self.survivor.person_id)
            if len(self.people) < 2:
                raise PlanError("a survivor scenario needs two people")
        st = self.settings
        if not 0 < st.success_target < 1:
            raise PlanError("success target must be within (0, 1)")
        if st.n_paths < 1:
            raise PlanError("n_paths must be positive")


def _check_weights(weights: Mapping[str, float], what: str) -> None:
    unknown = set(weights) - set(ASSET_CLASSES)
    if unknown:
        raise PlanError(f"{what}: unknown asset classes {sorted(unknown)}")
    if weights and (any(w < 0 for w in weights.values()) or abs(sum(weights.values()) - 1) > 1e-6):
        raise PlanError(f"{what}: weights must be non-negative and sum to 1")
