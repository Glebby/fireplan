"""Planner (M3): scenarios, the pots the planner sees, market presets and solves (ADR 0007)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fireplan_engine import PlanError, presets
from sqlalchemy.ext.asyncio import AsyncSession

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.models import Person, Scenario
from fireplan.planner.build import PlanBuildError, build_plan, pots_from_out, pots_to_out
from fireplan.planner.convert import rate, solve_out
from fireplan.planner.pots import PotData, live_pots
from fireplan.planner.runner import PlannerRunner, Superseded
from fireplan.portfolio.service import load_ledger
from fireplan.repositories.household import PeopleRepository
from fireplan.repositories.planner import ScenariosRepository
from fireplan.schemas.planner import (
    AssetClassAssumptionOut,
    MarketPreset,
    MarketPresetOut,
    PotOut,
    ScenarioCreate,
    ScenarioOut,
    ScenarioParams,
    ScenarioUpdate,
    SolveMode,
    SolveOut,
    SolveQuality,
    SolveRequest,
)

router = APIRouter(prefix="/planner", tags=["planner"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Scenario not found"}}
N_PATHS = {SolveQuality.DRAFT: 2_000, SolveQuality.FULL: 10_000}
DEFAULT_NAME = "My plan"


def get_runner(request: Request) -> PlannerRunner:
    runner: PlannerRunner = request.app.state.planner
    return runner


RunnerDep = Annotated[PlannerRunner, Depends(get_runner)]


def _today() -> date:
    return date.today()


def _scenario_out(s: Scenario) -> ScenarioOut:
    return ScenarioOut(
        id=s.id,
        name=s.name,
        is_default=s.is_default,
        params=ScenarioParams.model_validate(s.params),
        pinned=s.snapshot is not None,
        snapshot_at=s.snapshot_at,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


def _check_people(params: ScenarioParams, people: Sequence[Person]) -> None:
    """Every person a scenario refers to must be in this household (ADR 0005)."""
    ids = {p.id for p in people}
    refs: list[uuid.UUID] = []
    for s in params.streams:
        refs += [s.person_id] if s.person_id else []
        for a in (s.start, s.end):
            if a is not None and a.person_id is not None:
                refs.append(a.person_id)
    if params.survivor is not None:
        refs.append(params.survivor.person_id)
    if any(r not in ids for r in refs):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The scenario refers to a person who isn't in this household.",
        )


async def _get_or_404(repo: ScenariosRepository, scenario_id: uuid.UUID) -> Scenario:
    scenario = await repo.get(scenario_id)
    if scenario is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Scenario not found")
    return scenario


async def _ensure_default(db: AsyncSession, household_id: uuid.UUID) -> None:
    repo = ScenariosRepository(db, household_id)
    if await repo.get_default() is None:
        scenarios = await repo.list()
        if scenarios:
            scenarios[0].is_default = True
        else:
            await repo.add(
                Scenario(
                    name=DEFAULT_NAME,
                    is_default=True,
                    params=ScenarioParams().model_dump(mode="json"),
                )
            )
        await db.commit()


async def _live_pots(
    db: AsyncSession, household_id: uuid.UUID, people: Sequence[Person], params: ScenarioParams
) -> list[PotData]:
    today = _today()
    ledger = await load_ledger(db, household_id, until=today)
    unpriced = {a.asset_class: a.weight for a in params.unpriced_allocation}
    return live_pots(ledger, [p.id for p in people], unpriced, today)


# --- presets & pots -----------------------------------------------------------------------


@router.get("/presets")
async def list_presets(user: CurrentUserDep) -> list[MarketPresetOut]:
    """Market assumptions per preset (sources: docs/assumptions.md)."""
    out = []
    for name, market in presets().items():
        out.append(
            MarketPresetOut(
                name=MarketPreset(name),
                asset_classes=[
                    AssetClassAssumptionOut(
                        asset_class=c,
                        geometric=rate(r.geometric),
                        mean=rate(r.mean),
                        volatility=rate(r.volatility),
                    )
                    for c, r in market.returns.items()
                ],
                degrees_of_freedom=rate(market.degrees_of_freedom),
            )
        )
    return out


@router.get("/pots")
async def list_pots(user: CurrentUserDep, db: DbSession) -> list[PotOut]:
    """The live portfolio as the planner sees it (accounts marked `include_in_planner`)."""
    await _ensure_default(db, user.household_id)
    default = await ScenariosRepository(db, user.household_id).get_default()
    params = ScenarioParams.model_validate(default.params) if default else ScenarioParams()
    people = await PeopleRepository(db, user.household_id).list()
    return pots_to_out(await _live_pots(db, user.household_id, people, params))


# --- scenarios ----------------------------------------------------------------------------


@router.get("/scenarios")
async def list_scenarios(user: CurrentUserDep, db: DbSession) -> list[ScenarioOut]:
    """Saved scenarios, default first. A default scenario is created on first use."""
    await _ensure_default(db, user.household_id)
    scenarios = await ScenariosRepository(db, user.household_id).list()
    return [_scenario_out(s) for s in scenarios]


@router.post("/scenarios", status_code=status.HTTP_201_CREATED)
async def create_scenario(body: ScenarioCreate, user: CurrentUserDep, db: DbSession) -> ScenarioOut:
    _check_people(body.params, await PeopleRepository(db, user.household_id).list())
    repo = ScenariosRepository(db, user.household_id)
    is_default = body.is_default or await repo.get_default() is None
    if is_default:
        await repo.clear_default()
    scenario = await repo.add(
        Scenario(name=body.name, is_default=is_default, params=body.params.model_dump(mode="json"))
    )
    await db.commit()
    await db.refresh(scenario)
    return _scenario_out(scenario)


@router.get("/scenarios/{scenario_id}", responses=_NOT_FOUND)
async def get_scenario(scenario_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> ScenarioOut:
    scenario = await _get_or_404(ScenariosRepository(db, user.household_id), scenario_id)
    return _scenario_out(scenario)


@router.patch("/scenarios/{scenario_id}", responses=_NOT_FOUND)
async def update_scenario(
    scenario_id: uuid.UUID, body: ScenarioUpdate, user: CurrentUserDep, db: DbSession
) -> ScenarioOut:
    repo = ScenariosRepository(db, user.household_id)
    scenario = await _get_or_404(repo, scenario_id)
    if body.name is not None:
        scenario.name = body.name
    if body.params is not None:
        _check_people(body.params, await PeopleRepository(db, user.household_id).list())
        scenario.params = body.params.model_dump(mode="json")
    if body.is_default and not scenario.is_default:
        await repo.clear_default()
        scenario.is_default = True
    await db.commit()
    await db.refresh(scenario)
    return _scenario_out(scenario)


@router.delete(
    "/scenarios/{scenario_id}", status_code=status.HTTP_204_NO_CONTENT, responses=_NOT_FOUND
)
async def delete_scenario(scenario_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> Response:
    repo = ScenariosRepository(db, user.household_id)
    scenario = await _get_or_404(repo, scenario_id)
    was_default = scenario.is_default
    await repo.delete(scenario)
    if was_default:
        remaining = await repo.list()
        if remaining:
            remaining[0].is_default = True
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/scenarios/{scenario_id}/pin", responses=_NOT_FOUND)
async def pin_scenario(scenario_id: uuid.UUID, user: CurrentUserDep, db: DbSession) -> ScenarioOut:
    """Freezes today's pots into the scenario, so it no longer follows the live portfolio."""
    repo = ScenariosRepository(db, user.household_id)
    scenario = await _get_or_404(repo, scenario_id)
    params = ScenarioParams.model_validate(scenario.params)
    people = await PeopleRepository(db, user.household_id).list()
    pots = pots_to_out(await _live_pots(db, user.household_id, people, params))
    scenario.snapshot = [p.model_dump(mode="json") for p in pots]
    scenario.snapshot_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(scenario)
    return _scenario_out(scenario)


@router.delete("/scenarios/{scenario_id}/pin", responses=_NOT_FOUND)
async def unpin_scenario(
    scenario_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> ScenarioOut:
    repo = ScenariosRepository(db, user.household_id)
    scenario = await _get_or_404(repo, scenario_id)
    scenario.snapshot = None
    scenario.snapshot_at = None
    await db.commit()
    await db.refresh(scenario)
    return _scenario_out(scenario)


# --- solves -------------------------------------------------------------------------------


@router.post(
    "/solve",
    responses={
        **_NOT_FOUND,
        409: {"description": "Superseded by a newer request on the same channel"},
        422: {"description": "The scenario can't be solved (e.g. no people)"},
    },
)
async def solve(
    body: SolveRequest, user: CurrentUserDep, db: DbSession, runner: RunnerDep
) -> SolveOut:
    """Mode `spend`: sustainable monthly spend at a retirement age. Mode `age`: earliest
    retirement age at a monthly spend. Amounts are real (today's money), net of tax."""
    scenario = await _get_or_404(ScenariosRepository(db, user.household_id), body.scenario_id)
    params = body.params or ScenarioParams.model_validate(scenario.params)
    people = await PeopleRepository(db, user.household_id).list()
    _check_people(params, people)
    pinned_at = scenario.snapshot_at
    if scenario.snapshot is not None:
        pots = pots_from_out([PotOut.model_validate(p) for p in scenario.snapshot])
    else:
        pots = await _live_pots(db, user.household_id, people, params)
    n_paths = N_PATHS[body.quality]
    try:
        plan = build_plan(params, people, pots, today=_today(), n_paths=n_paths)
    except PlanBuildError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    # Don't hold a database connection while the engine runs.
    await db.close()
    try:
        result, elapsed = await runner.solve(
            user.household_id,
            plan,
            mode=body.mode.value,
            retirement_age_years=(
                body.retirement_age_months / 12.0
                if body.mode is SolveMode.SPEND and body.retirement_age_months is not None
                else None
            ),
            monthly_spend=(
                float(body.monthly_spend)
                if body.mode is SolveMode.AGE and body.monthly_spend is not None
                else None
            ),
            n_paths=n_paths,
            sensitivities=body.sensitivities,
            channel=body.channel,
        )
    except Superseded as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "superseded") from exc
    except PlanError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return solve_out(
        result,
        plan,
        params,
        pots_to_out(pots),
        elapsed_ms=elapsed,
        n_paths=n_paths,
        pinned_at=pinned_at,
    )
