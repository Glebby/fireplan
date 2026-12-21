"""Planner scenarios and pots must never leak or be referenced across households (ADR 0005)."""

from __future__ import annotations

from decimal import Decimal

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, create_foreign_household, make_client
from .portfolio_helpers import add_tx, make_account, post_ok


async def test_planner_is_isolated_between_households(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    me = await post_ok(client, "/api/people", {"name": "Mine", "date_of_birth": "1980-01-01"})
    isa = await make_account(client, owner_person_id=me["id"])
    await add_tx(client, isa["id"], type="deposit", amount="1000")
    joint = await make_account(client, name="Joint", wrapper="gia")
    await add_tx(client, joint["id"], type="deposit", amount="1000")
    mine = await post_ok(client, "/api/planner/scenarios", {"name": "Mine"})

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)

        # They see only their own (auto-created) default scenario and no pots.
        theirs = (await intruder.get("/api/planner/scenarios")).json()
        assert [s["name"] for s in theirs] == ["My plan"]
        assert (await intruder.get("/api/planner/pots")).json() == []

        s = mine["id"]
        not_found = [
            ("GET", f"/api/planner/scenarios/{s}", None),
            ("PATCH", f"/api/planner/scenarios/{s}", {"name": "pwned"}),
            ("DELETE", f"/api/planner/scenarios/{s}", None),
            ("POST", f"/api/planner/scenarios/{s}/pin", None),
            ("DELETE", f"/api/planner/scenarios/{s}/pin", None),
            (
                "POST",
                "/api/planner/solve",
                {"scenario_id": s, "mode": "spend", "retirement_age_months": 780},
            ),
        ]
        for method, url, body in not_found:
            response = await intruder.request(method, url, json=body)
            assert response.status_code == 404, (method, url, response.status_code)

        # My person ids can't be smuggled into their scenarios or solves.
        mine_stream = {"name": "X", "kind": "employment", "amount": "1", "person_id": me["id"]}
        anchored = {
            "name": "X",
            "kind": "employment",
            "amount": "1",
            "end": {"kind": "retirement", "person_id": me["id"]},
        }
        survivor = {"survivor": {"person_id": me["id"], "death_age_years": 80}}
        their_id = theirs[0]["id"]
        for params in ({"streams": [mine_stream]}, {"streams": [anchored]}, survivor):
            response = await intruder.post(
                "/api/planner/scenarios", json={"name": "X", "params": params}
            )
            assert response.status_code == 422 and "household" in response.text, response.text
            response = await intruder.patch(
                f"/api/planner/scenarios/{their_id}", json={"params": params}
            )
            assert response.status_code == 422 and "household" in response.text, response.text
            response = await intruder.post(
                "/api/planner/solve",
                json={
                    "scenario_id": their_id,
                    "params": params,
                    "mode": "spend",
                    "retirement_age_months": 780,
                },
            )
            assert response.status_code == 422 and "household" in response.text, response.text

        # Pinning their scenario captures nothing of mine.
        pinned = await intruder.post(f"/api/planner/scenarios/{their_id}/pin")
        assert pinned.status_code == 200

    # Nothing of mine changed; my pots don't include anything of theirs.
    assert (await client.get(f"/api/planner/scenarios/{s}")).json()["name"] == "Mine"
    assert [x["name"] for x in (await client.get("/api/planner/scenarios")).json()] == ["Mine"]
    pots = (await client.get("/api/planner/pots")).json()
    assert {(p["wrapper"], Decimal(p["value"])) for p in pots} == {
        ("isa", Decimal(1000)),
        ("gia", Decimal(1000)),
    }
