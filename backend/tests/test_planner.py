"""Planner API (M3): pots, scenarios, solves. Fictional data only."""

from __future__ import annotations

import dataclasses
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import anyio
from fireplan.models import Person, TaxRegion
from fireplan.planner.build import build_plan
from fireplan.planner.pots import PotData
from fireplan.planner.runner import PlannerRunner, Superseded, plan_fingerprint
from fireplan.schemas.planner import ScenarioParams
from fireplan_engine import PotWrapper
from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import add_tx, make_account, post_ok

Json = dict[str, Any]


async def _people(client: AsyncClient) -> tuple[Json, Json]:
    me = await post_ok(
        client, "/api/people", {"name": "Ann", "date_of_birth": "1980-03-15", "is_primary": True}
    )
    partner = await post_ok(client, "/api/people", {"name": "Ben", "date_of_birth": "1982-07-01"})
    return me, partner


async def _default_scenario(client: AsyncClient) -> Json:
    scenarios = (await client.get("/api/planner/scenarios")).json()
    default: Json = next(s for s in scenarios if s["is_default"])
    return default


def _pot(pots: list[Json], owner: str, wrapper: str) -> Json:
    return next(p for p in pots if p["owner_person_id"] == owner and p["wrapper"] == wrapper)


async def _portfolio(client: AsyncClient, me: Json) -> None:
    isa = await make_account(client, owner_person_id=me["id"])
    await add_tx(client, isa["id"], type="deposit", amount="100000")
    pension = await make_account(
        client, name="Work pension", wrapper="workplace_dc", owner_person_id=me["id"]
    )
    response = await client.put(
        f"/api/accounts/{pension['id']}/valuations",
        json={"valuation_date": "2025-01-02", "value": "200000"},
    )
    assert response.status_code in (200, 201), response.text


async def test_pots_aggregate_accounts(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    me, partner = await _people(client)
    await _portfolio(client, me)
    joint = await make_account(client, name="Joint GIA", wrapper="gia")
    await add_tx(client, joint["id"], type="deposit", amount="1000")
    excluded = await make_account(
        client, name="Rainy day", wrapper="cash", owner_person_id=me["id"]
    )
    await client.patch(f"/api/accounts/{excluded['id']}", json={"include_in_planner": False})
    await client.put(
        f"/api/accounts/{excluded['id']}/valuations",
        json={"valuation_date": "2025-01-02", "value": "999"},
    )
    db = await make_account(client, name="Final salary", wrapper="db_pension")
    await client.put(
        f"/api/accounts/{db['id']}/valuations",
        json={"valuation_date": "2025-01-02", "value": "50000"},
    )

    pots = (await client.get("/api/planner/pots")).json()
    assert {(p["owner_person_id"], p["wrapper"]) for p in pots} == {
        (me["id"], "isa"),
        (me["id"], "pension"),
        (me["id"], "gia"),
        (partner["id"], "gia"),
    }
    assert Decimal(_pot(pots, me["id"], "isa")["value"]) == 100000
    # Joint accounts are split equally.
    assert Decimal(_pot(pots, me["id"], "gia")["value"]) == 500
    assert Decimal(_pot(pots, partner["id"], "gia")["value"]) == 500
    assert Decimal(_pot(pots, partner["id"], "gia")["cost_basis"]) == 500
    # Manual accounts get the assumed allocation.
    pension = _pot(pots, me["id"], "pension")
    assert Decimal(pension["value"]) == 200000
    assert {a["asset_class"]: Decimal(a["weight"]) for a in pension["allocation"]} == {
        "global_equity": Decimal("0.8"),
        "global_bonds": Decimal("0.2"),
    }


async def test_scenario_crud_and_default(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    me, partner = await _people(client)
    first = await _default_scenario(client)
    assert first["name"] == "My plan" and first["pinned"] is False
    assert len((await client.get("/api/planner/scenarios")).json()) == 1

    params: Json = {
        "retirement_age_months": 60 * 12,
        "streams": [
            {
                "name": "Ben's salary",
                "kind": "employment",
                "amount": "2500",
                "person_id": partner["id"],
                "end": {"kind": "retirement", "person_id": partner["id"]},
            }
        ],
    }
    second = await post_ok(
        client, "/api/planner/scenarios", {"name": "Early", "params": params, "is_default": True}
    )
    assert second["is_default"] and second["params"]["streams"][0]["amount"] == "2500"
    listed = {s["id"]: s["is_default"] for s in (await client.get("/api/planner/scenarios")).json()}
    assert listed == {first["id"]: False, second["id"]: True}

    patched = await client.patch(
        f"/api/planner/scenarios/{first['id']}", json={"name": "Later", "is_default": True}
    )
    assert patched.status_code == 200 and patched.json()["name"] == "Later"
    assert (await _default_scenario(client))["id"] == first["id"]

    # Deleting the default promotes another scenario.
    assert (await client.delete(f"/api/planner/scenarios/{first['id']}")).status_code == 204
    assert (await _default_scenario(client))["id"] == second["id"]
    missing = await client.get(f"/api/planner/scenarios/{first['id']}")
    assert missing.status_code == 404

    # Unknown people and invalid params are rejected.
    bad = {"params": {"survivor": {"person_id": str(uuid.uuid4()), "death_age_years": 80}}}
    response = await client.post("/api/planner/scenarios", json={"name": "Bad", **bad})
    assert response.status_code == 422
    response = await client.patch(f"/api/planner/scenarios/{second['id']}", json=bad)
    assert response.status_code == 422
    response = await client.patch(
        f"/api/planner/scenarios/{second['id']}",
        json={"params": {"success_target": "1.5"}},
    )
    assert response.status_code == 422
    # A stream anchored on the primary's own retirement is fine.
    ok = {"params": {"streams": [{**params["streams"][0], "person_id": me["id"]}]}}
    response = await client.patch(f"/api/planner/scenarios/{second['id']}", json=ok)
    assert response.status_code == 200, response.text


async def test_solve_both_modes(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    me, _ = await _people(client)
    await _portfolio(client, me)
    scenario = await _default_scenario(client)

    spend = await post_ok(
        client,
        "/api/planner/solve",
        {
            "scenario_id": scenario["id"],
            "mode": "spend",
            "retirement_age_months": 65 * 12,
            "quality": "draft",
            "sensitivities": False,
        },
        status=200,
    )
    assert spend["feasible"] and spend["mode"] == "spend"
    monthly = Decimal(spend["monthly_spend"])
    assert monthly > 0 and monthly % 10 == 0
    assert Decimal(spend["success_rate"]) >= Decimal("0.9")
    assert spend["deterministic_monthly_spend"] is not None
    evaluation = spend["evaluation"]
    assert evaluation["n_paths"] == 2000 and evaluation["fan"] and evaluation["income"]
    assert spend["assumptions"]["n_paths"] == 2000
    assert spend["assumptions"]["start"] == date.today().replace(day=1).isoformat()
    assert {p["wrapper"] for p in spend["pots"]} == {"isa", "pension"}

    age = await post_ok(
        client,
        "/api/planner/solve",
        {
            "scenario_id": scenario["id"],
            "mode": "age",
            "monthly_spend": str(monthly),
            "quality": "draft",
            "sensitivities": True,
        },
        status=200,
    )
    assert age["feasible"]
    # What Mode A found sustainable at 65 is possible by 65 (same draws), and not much earlier
    # (the spend sits on a £10 grid, so a month or two earlier may also meet the target).
    assert 64 * 12 <= age["retirement_age_months"] <= 65 * 12
    assert age["sensitivities"]

    # Unsaved params can be solved without saving them.
    cautious = await post_ok(
        client,
        "/api/planner/solve",
        {
            "scenario_id": scenario["id"],
            "params": {**scenario["params"], "market_preset": "cautious"},
            "mode": "spend",
            "retirement_age_months": 65 * 12,
            "quality": "draft",
            "sensitivities": False,
            "channel": f"compare-{scenario['id']}",  # the app's comparison channels
        },
        status=200,
    )
    assert Decimal(cautious["monthly_spend"]) < monthly
    assert cautious["assumptions"]["market_preset"] == "cautious"

    # Infeasible: far too much spending at the latest retirement age.
    infeasible = await post_ok(
        client,
        "/api/planner/solve",
        {
            "scenario_id": scenario["id"],
            "mode": "age",
            "monthly_spend": "50000",
            "quality": "draft",
        },
        status=200,
    )
    assert not infeasible["feasible"] and infeasible["retirement_age_months"] is None
    assert infeasible["best_success_rate"] is not None


async def test_solve_needs_people(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    scenario = await _default_scenario(client)
    response = await client.post(
        "/api/planner/solve",
        json={"scenario_id": scenario["id"], "mode": "spend", "retirement_age_months": 780},
    )
    assert response.status_code == 422
    assert "person" in response.json()["detail"]
    # Mode-specific inputs are required.
    response = await client.post(
        "/api/planner/solve", json={"scenario_id": scenario["id"], "mode": "age"}
    )
    assert response.status_code == 422


async def test_pinned_snapshot(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    me, _ = await _people(client)
    isa = await make_account(client, owner_person_id=me["id"])
    await add_tx(client, isa["id"], type="deposit", amount="100000")
    scenario = await _default_scenario(client)

    pinned = await post_ok(client, f"/api/planner/scenarios/{scenario['id']}/pin", {}, status=200)
    assert pinned["pinned"] and pinned["snapshot_at"]
    await add_tx(client, isa["id"], type="deposit", amount="50000")

    body = {
        "scenario_id": scenario["id"],
        "mode": "spend",
        "retirement_age_months": 780,
        "quality": "draft",
        "sensitivities": False,
    }
    result = await post_ok(client, "/api/planner/solve", body, status=200)
    assert [Decimal(p["value"]) for p in result["pots"]] == [100000]
    assert result["assumptions"]["pinned_snapshot_at"] is not None

    unpinned = await client.delete(f"/api/planner/scenarios/{scenario['id']}/pin")
    assert unpinned.status_code == 200 and not unpinned.json()["pinned"]
    result = await post_ok(client, "/api/planner/solve", body, status=200)
    assert [Decimal(p["value"]) for p in result["pots"]] == [150000]


async def test_solve_with_glide_path(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    me, _ = await _people(client)
    await _portfolio(client, me)
    scenario = await _default_scenario(client)
    glide = {
        "target": [
            {"asset_class": "global_equity", "weight": "0.3"},
            {"asset_class": "global_bonds", "weight": "0.7"},
        ],
        "start_years_from_retirement": -5,
        "end_years_from_retirement": 5,
    }
    body: Json = {
        "scenario_id": scenario["id"],
        "params": {**scenario["params"], "glide_path": glide},
        "mode": "spend",
        "retirement_age_months": 65 * 12,
        "quality": "draft",
        "sensitivities": False,
    }
    result = await post_ok(client, "/api/planner/solve", body, status=200)
    assert result["feasible"] and result["assumptions"]["glide_path"] is True
    saved = await client.patch(
        f"/api/planner/scenarios/{scenario['id']}", json={"params": body["params"]}
    )
    assert saved.status_code == 200 and saved.json()["params"]["glide_path"] == glide
    # Weights must add up to 1, and the path must not end before it starts.
    bad_mix = {**glide, "target": [{"asset_class": "global_bonds", "weight": "0.7"}]}
    for bad in (bad_mix, {**glide, "start_years_from_retirement": 6}):
        response = await client.post(
            "/api/planner/solve", json={**body, "params": {**body["params"], "glide_path": bad}}
        )
        assert response.status_code == 422, bad


def test_build_plan_maps_glide_path() -> None:
    params = ScenarioParams.model_validate(
        {
            "glide_path": {
                "target": [{"asset_class": "uk_gilts", "weight": "1"}],
                "start_years_from_retirement": -8,
                "end_years_from_retirement": 2,
            }
        }
    )
    plan = build_plan(params, *_plan_inputs(), today=date(2026, 12, 1), n_paths=2000)
    assert plan.glide_path is not None
    assert dict(plan.glide_path.target) == {"uk_gilts": 1.0}
    assert plan.glide_path.start_years_from_retirement == -8
    assert plan.glide_path.end_years_from_retirement == 2


def _plan_inputs() -> tuple[list[Person], list[PotData]]:
    person = Person(
        id=uuid.uuid4(),
        name="Ann",
        date_of_birth=date(1980, 3, 15),
        tax_region=TaxRegion.RUK,
        is_primary=True,
    )
    pot = PotData(
        owner_person_id=person.id,
        wrapper=PotWrapper.ISA,
        value=Decimal(300000),
        cost_basis=Decimal(300000),
        by_class={},
    )
    return [person], [pot]


def _plan() -> Any:
    person = Person(
        id=uuid.uuid4(),
        name="Ann",
        date_of_birth=date(1980, 3, 15),
        tax_region=TaxRegion.RUK,
        is_primary=True,
    )
    pot = PotData(
        owner_person_id=person.id,
        wrapper=PotWrapper.ISA,
        value=Decimal(300000),
        cost_basis=Decimal(300000),
        by_class={},
    )
    return build_plan(ScenarioParams(), [person], [pot], today=date(2026, 12, 1), n_paths=2000)


def test_fingerprint_ignores_n_paths() -> None:
    plan = _plan()
    other = dataclasses.replace(plan, settings=dataclasses.replace(plan.settings, n_paths=10_000))
    assert plan_fingerprint(plan) == plan_fingerprint(other)


async def test_runner_supersedes_queued_requests() -> None:
    runner = PlannerRunner(max_concurrency=1)
    plan = _plan()
    household = uuid.uuid4()
    outcomes: dict[str, Any] = {}

    async def run(name: str, channel: str) -> None:
        try:
            result, _ = await runner.solve(
                household,
                plan,
                mode="spend",
                retirement_age_years=65.0,
                monthly_spend=None,
                n_paths=2000,
                sensitivities=False,
                channel=channel,
            )
            outcomes[name] = result
        except Superseded:
            outcomes[name] = "superseded"

    blocker = object()
    await runner._limiter.acquire_on_behalf_of(blocker)  # all slots busy
    async with anyio.create_task_group() as tg:
        tg.start_soon(run, "old", "slider")
        await anyio.wait_all_tasks_blocked()
        tg.start_soon(run, "new", "slider")
        tg.start_soon(run, "other", "compare")
        await anyio.wait_all_tasks_blocked()
        runner._limiter.release_on_behalf_of(blocker)
    assert outcomes["old"] == "superseded"
    assert outcomes["new"].feasible and outcomes["other"].feasible
    assert outcomes["new"].monthly_spend == outcomes["other"].monthly_spend
