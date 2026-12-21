"""Engine outputs: single-plan evaluation and solver answers (real terms, base currency)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class YearPoint:
    """One point on a fan chart / income chart, in today's money."""

    tax_year: int
    primary_age_years: float
    value: float


@dataclass(frozen=True, slots=True)
class FanSeries:
    """Percentile fan of liquid wealth over time (real)."""

    years: tuple[YearPoint, ...] = ()

    @property
    def ages(self) -> tuple[float, ...]:
        return tuple(p.primary_age_years for p in self.years)

    @property
    def values(self) -> tuple[float, ...]:
        return tuple(p.value for p in self.years)


@dataclass(frozen=True, slots=True)
class FanChart:
    p10: FanSeries
    p50: FanSeries
    p90: FanSeries


@dataclass(frozen=True, slots=True)
class IncomeYear:
    """Average annual income sources in a year of the *deterministic* run at the solved plan."""

    tax_year: int
    primary_age_years: float
    net_stream_income: float  # salaries, state/DB/annuity/rental net of tax... see below
    taxable_stream_income: float  # gross taxable income streams
    pension_drawdown: float
    gia_drawdown: float
    cash_drawdown: float
    isa_drawdown: float
    lisa_drawdown: float
    contributions: float  # deposits into pots
    one_off_inflows: float
    spending: float
    tax: float  # income tax + NI + CGT on the year's flows (deterministic)
    # Pension tax-free cash taken (UFPLS share of drawdown, or the upfront lump sum).
    tax_free_cash: float = 0.0


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Result of running one plan at one retirement age and spend level."""

    retirement_age_months: int | None  # primary; None = already retired
    monthly_spend: float  # headline (go-go) real monthly spend being tested
    success_rate: float  # fraction of paths ending >= legacy floor at every month
    essentials_success_rate: float  # same, with spending fixed at the essential level
    mean_legacy: float  # mean real liquid wealth at the horizon
    median_legacy: float
    p10_legacy: float
    depletion_ages: tuple[
        float, ...
    ] = ()  # primary age (years) at first month below floor, failing paths
    fan: FanChart | None = None
    income: tuple[IncomeYear, ...] = ()
    deterministic_legacy: float = 0.0
    n_paths: int = 0

    @property
    def deterministic_success(self) -> bool:
        return self.deterministic_legacy >= 0.0

    @property
    def depletion_p50_age(self) -> float | None:
        if not self.depletion_ages:
            return None
        s = sorted(self.depletion_ages)
        return s[len(s) // 2]

    @property
    def depletion_p90_age(self) -> float | None:
        if not self.depletion_ages:
            return None
        s = sorted(self.depletion_ages)
        return s[min(len(s) - 1, int(0.9 * len(s)))]


@dataclass(frozen=True, slots=True)
class Sensitivity:
    label: str
    monthly_spend: float | None = None
    retirement_age_years: float | None = None
    success_rate: float | None = None


@dataclass(frozen=True, slots=True)
class SolveResult:
    mode: str  # "spend" (Mode A) or "age" (Mode B)
    feasible: bool
    monthly_spend: float | None  # Mode A answer, or the spend tested / achievable in Mode B
    retirement_age_years: float | None  # Mode B answer, or the age tested in Mode A
    success_rate: float | None
    target: float
    deterministic_monthly_spend: float | None = None
    deterministic_retirement_age_years: float | None = None
    # Infeasibility detail (Mode A or B): the best the target could buy, or the success reached.
    best_success_rate: float | None = None
    best_monthly_spend: float | None = None
    best_retirement_age_years: float | None = None
    sensitivities: tuple[Sensitivity, ...] = ()
    evaluation: Evaluation | None = None
    notes: tuple[str, ...] = ()
    assumptions: dict[str, object] = field(default_factory=dict)
