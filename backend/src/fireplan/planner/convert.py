"""Engine results (floats) -> API models (rounded decimals)."""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal

from fireplan_engine import PlanInput, SolveResult

from fireplan.schemas.planner import (
    AssumptionsOut,
    EvaluationOut,
    FanPointOut,
    IncomeRowOut,
    MarketPreset,
    PotOut,
    ScenarioParams,
    SensitivityOut,
    SolveMode,
    SolveOut,
)


def money(x: float) -> Decimal:
    """Whole pence (real pounds)."""
    return Decimal(repr(round(x, 2)))


def rate(x: float) -> Decimal:
    return Decimal(repr(round(x, 6)))


def age(x: float) -> Decimal:
    return Decimal(repr(round(x, 4)))


def _opt(x: float | None) -> Decimal | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return rate(x)


def _months(years: float | None) -> int | None:
    return None if years is None else round(years * 12)


def solve_out(
    result: SolveResult,
    plan: PlanInput,
    params: ScenarioParams,
    pots: list[PotOut],
    *,
    elapsed_ms: int,
    n_paths: int,
    pinned_at: datetime | None,
) -> SolveOut:
    ev = result.evaluation
    evaluation = None
    if ev is not None:
        fan = []
        if ev.fan is not None:
            for p10, p50, p90 in zip(
                ev.fan.p10.years, ev.fan.p50.years, ev.fan.p90.years, strict=True
            ):
                fan.append(
                    FanPointOut(
                        tax_year=p50.tax_year,
                        age_years=age(p50.primary_age_years),
                        p10=money(p10.value),
                        p50=money(p50.value),
                        p90=money(p90.value),
                    )
                )
        income = [
            IncomeRowOut(
                tax_year=r.tax_year,
                age_years=age(r.primary_age_years),
                net_stream_income=money(r.net_stream_income),
                taxable_stream_income=money(r.taxable_stream_income),
                pension_drawdown=money(r.pension_drawdown),
                gia_drawdown=money(r.gia_drawdown),
                cash_drawdown=money(r.cash_drawdown),
                isa_drawdown=money(r.isa_drawdown),
                lisa_drawdown=money(r.lisa_drawdown),
                tax_free_cash=money(r.tax_free_cash),
                contributions=money(r.contributions),
                one_off_inflows=money(r.one_off_inflows),
                spending=money(r.spending),
                tax=money(r.tax),
            )
            for r in ev.income
        ]
        dep = ev.depletion_p50_age
        evaluation = EvaluationOut(
            success_rate=rate(ev.success_rate),
            essentials_success_rate=_opt(ev.essentials_success_rate),
            median_legacy=money(ev.median_legacy),
            p10_legacy=money(ev.p10_legacy),
            mean_legacy=money(ev.mean_legacy),
            deterministic_legacy=money(ev.deterministic_legacy),
            depletion_p50_age_years=age(dep) if dep is not None else None,
            fan=fan,
            income=income,
            n_paths=ev.n_paths,
        )
    st = plan.settings
    return SolveOut(
        mode=SolveMode(result.mode),
        feasible=result.feasible,
        monthly_spend=money(result.monthly_spend) if result.monthly_spend is not None else None,
        retirement_age_months=_months(result.retirement_age_years),
        success_rate=_opt(result.success_rate),
        target=rate(result.target),
        deterministic_monthly_spend=(
            money(result.deterministic_monthly_spend)
            if result.deterministic_monthly_spend is not None
            else None
        ),
        deterministic_retirement_age_months=_months(result.deterministic_retirement_age_years),
        best_success_rate=_opt(result.best_success_rate),
        best_retirement_age_months=_months(result.best_retirement_age_years),
        sensitivities=[
            SensitivityOut(
                label=s.label,
                monthly_spend=money(s.monthly_spend) if s.monthly_spend is not None else None,
                retirement_age_months=_months(s.retirement_age_years),
                success_rate=_opt(s.success_rate),
            )
            for s in result.sensitivities
        ],
        evaluation=evaluation,
        notes=list(result.notes),
        assumptions=AssumptionsOut(
            market_preset=MarketPreset(params.market_preset),
            cpi=rate(st.cpi),
            success_target=rate(st.success_target),
            legacy_floor=money(st.legacy_floor),
            horizon_age_years=st.horizon_age_years,
            n_paths=n_paths,
            seed=st.seed,
            start=plan.start,
            survivor=plan.survivor is not None,
            glide_path=plan.glide_path is not None,
            pinned_snapshot_at=pinned_at,
        ),
        pots=pots,
        elapsed_ms=elapsed_ms,
    )
