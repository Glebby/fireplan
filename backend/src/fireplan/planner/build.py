"""Builds an engine `PlanInput` from scenario params, the household's people and pots."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal

from fireplan_engine import (
    Anchor,
    CareBump,
    GlidePath,
    PlanInput,
    PlanSettings,
    Pot,
    PotWrapper,
    SpendingPhase,
    SpendingProfile,
    Stream,
    StreamKind,
    Survivor,
    build_market,
)
from fireplan_engine import Person as EnginePerson
from fireplan_engine import TaxRegion as EngineTaxRegion

from fireplan.models import AssetClass, Person
from fireplan.planner.pots import PotData
from fireplan.schemas.planner import AnchorIn, PotOut, ScenarioParams
from fireplan.schemas.portfolio import AllocationOut


class PlanBuildError(ValueError):
    """The scenario can't be turned into a plan (unknown people, no people, ...)."""


def _f(value: Decimal) -> float:
    return float(value)


def pot_id(person_id: uuid.UUID | str, wrapper: PotWrapper) -> str:
    return f"{person_id}:{wrapper.value}"


def pots_to_out(pots: Sequence[PotData]) -> list[PotOut]:
    return [
        PotOut(
            owner_person_id=p.owner_person_id,
            wrapper=p.wrapper,
            value=p.value,
            cost_basis=p.cost_basis if p.wrapper is PotWrapper.GIA else None,
            allocation=[
                AllocationOut(asset_class=c, weight=w.quantize(Decimal("0.000001")))
                for c, w in sorted(p.weights().items(), key=lambda kv: -kv[1])
            ],
            account_ids=list(p.account_ids),
            estimated=p.estimated,
            allocation_guessed=p.allocation_guessed,
        )
        for p in pots
    ]


def pots_from_out(pots: Sequence[PotOut]) -> list[PotData]:
    """Rebuilds pots from a pinned snapshot."""
    out = []
    for p in pots:
        out.append(
            PotData(
                owner_person_id=p.owner_person_id,
                wrapper=p.wrapper,
                value=p.value,
                cost_basis=p.cost_basis if p.cost_basis is not None else p.value,
                by_class={a.asset_class: p.value * a.weight for a in p.allocation},
                account_ids=list(p.account_ids),
                estimated=p.estimated,
                allocation_guessed=p.allocation_guessed,
            )
        )
    return out


def _weights(by_class: dict[AssetClass, float]) -> dict[str, float]:
    total = sum(v for v in by_class.values() if v > 0)
    if total <= 0:
        return {}
    return {str(c.value): v / total for c, v in by_class.items() if v > 0}


def build_plan(
    params: ScenarioParams,
    people: Sequence[Person],
    pots: Sequence[PotData],
    *,
    today: date,
    n_paths: int,
) -> PlanInput:
    if not people:
        raise PlanBuildError("Add at least one person (with a date of birth) to use the planner.")
    primary = next((p for p in people if p.is_primary), people[0])
    ids = {p.id for p in people}
    pid = {p.id: str(p.id) for p in people}

    def person(ref: uuid.UUID | None) -> str:
        if ref is None:
            return pid[primary.id]
        if ref not in ids:
            raise PlanBuildError("The scenario refers to a person who isn't in this household.")
        return pid[ref]

    others = [p for p in people if p.id != primary.id]
    engine_people = tuple(
        EnginePerson(
            id=pid[p.id],
            birth_date=p.date_of_birth,
            tax_region=EngineTaxRegion(p.tax_region.value),
            retirement_age_months=(
                params.partner_retirement_age_months if p.id != primary.id else None
            ),
        )
        for p in [primary, *others]
    )

    unpriced = {a.asset_class: _f(a.weight) for a in params.unpriced_allocation}
    fee = _f(params.fee_rate)
    engine_pots: dict[str, Pot] = {}
    for p in pots:
        wrapper = p.wrapper
        by_class = {c: _f(v) for c, v in p.by_class.items()}
        engine_pots[pot_id(p.owner_person_id, wrapper)] = Pot(
            id=pot_id(p.owner_person_id, wrapper),
            owner_id=person(p.owner_person_id),
            wrapper=wrapper,
            value=max(0.0, _f(p.value)),
            allocation=_weights(by_class),
            cost_basis=_f(p.cost_basis) if wrapper is PotWrapper.GIA else None,
            fee_rate=0.0 if wrapper is PotWrapper.CASH else fee,
        )

    def ensure_pot(owner: str, wrapper: PotWrapper) -> str:
        key = f"{owner}:{wrapper.value}"
        if key not in engine_pots:
            engine_pots[key] = Pot(
                id=key,
                owner_id=owner,
                wrapper=wrapper,
                value=0.0,
                allocation=(
                    {"cash": 1.0}
                    if wrapper is PotWrapper.CASH
                    else {str(c.value): w for c, w in unpriced.items()}
                ),
                fee_rate=0.0 if wrapper is PotWrapper.CASH else fee,
            )
        return key

    def anchor(a: AnchorIn | None) -> Anchor | None:
        if a is None:
            return None
        return Anchor(
            kind=a.kind,
            on=a.on,
            person_id=person(a.person_id) if a.person_id is not None else None,
            years=a.years,
            months=a.months,
        )

    streams: list[Stream] = []
    for s in params.streams:
        owner = person(s.person_id)
        target = None
        inflow = s.kind is StreamKind.CONTRIBUTION or (
            s.kind is StreamKind.ONE_OFF and s.amount > 0
        )
        if inflow and s.target_wrapper is not None:
            target = ensure_pot(owner, s.target_wrapper)
        streams.append(
            Stream(
                id=s.id,
                kind=s.kind,
                amount=_f(s.amount),
                frequency=s.frequency,
                person_id=owner,
                start=anchor(s.start),
                end=anchor(s.end),
                real_growth=_f(s.real_growth),
                taxable=s.taxable,
                target_pot_id=target,
                survivor_fraction=_f(s.survivor_fraction),
            )
        )
    if params.tax_free_cash.value == "upfront":
        # The upfront lump sum lands in the person's cash pot.
        for engine_pot in list(engine_pots.values()):
            if engine_pot.wrapper is PotWrapper.PENSION:
                ensure_pot(engine_pot.owner_id, PotWrapper.CASH)

    sp = params.spending
    spending = SpendingProfile(
        mode=sp.mode,
        phases=tuple(SpendingPhase(ph.from_age_years, _f(ph.ratio)) for ph in sp.phases),
        decline_rate=_f(sp.decline_rate),
        care=(
            CareBump(sp.care.from_age_years, sp.care.years, _f(sp.care.extra_ratio))
            if sp.care is not None
            else None
        ),
        essential_monthly=_f(sp.essential_monthly),
        survivor_ratio=_f(sp.survivor_ratio),
    )
    glide = None
    if params.glide_path is not None:
        glide = GlidePath(
            target={str(a.asset_class.value): _f(a.weight) for a in params.glide_path.target},
            start_years_from_retirement=params.glide_path.start_years_from_retirement,
            end_years_from_retirement=params.glide_path.end_years_from_retirement,
        )
    survivor = None
    if params.survivor is not None:
        if len(people) != 2:
            raise PlanBuildError("The survivor scenario needs exactly two people.")
        survivor = Survivor(person(params.survivor.person_id), params.survivor.death_age_years)

    settings = PlanSettings(
        success_target=_f(params.success_target),
        legacy_floor=_f(params.legacy_floor),
        horizon_age_years=params.horizon_age_years,
        max_retirement_age_years=params.max_retirement_age_years,
        n_paths=n_paths,
        cpi=_f(params.cpi),
        tax_free_cash=params.tax_free_cash,
        linked_retirement=params.linked_retirement,
    )
    return PlanInput(
        start=date(today.year, today.month, 1),
        people=engine_people,
        primary_person_id=pid[primary.id],
        pots=tuple(engine_pots.values()),
        streams=tuple(streams),
        spending=spending,
        market=build_market(params.market_preset.value),
        settings=settings,
        glide_path=glide,
        survivor=survivor,
    )
