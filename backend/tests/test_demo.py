from __future__ import annotations

from datetime import date

import pytest
from fastapi import FastAPI
from fireplan.demo import DemoExists, seed_demo
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import login_on

TODAY = date(2026, 6, 15)


async def test_seed_demo_builds_a_valued_household(
    app: FastAPI, client: AsyncClient, db: async_sessionmaker[AsyncSession]
) -> None:
    async with db() as session:
        await seed_demo(session, email="demo@example.com", today=TODAY)
        await session.commit()
    await login_on(app, client, "demo@example.com")

    people = (await client.get("/api/people")).json()
    assert [(p["name"], p["is_primary"]) for p in people] == [
        ("Alex Example", True),
        ("Sam Example", False),
    ]
    accounts = {a["name"]: a for a in (await client.get("/api/accounts")).json()}
    assert len(accounts) == 8
    assert accounts["Home"]["include_in_planner"] is False
    assert accounts["Joint GIA"]["owner_person_id"] is None

    holdings = (
        await client.get(
            f"/api/accounts/{accounts['Sam ISA']['id']}/holdings",
            params={"as_of": TODAY.isoformat()},
        )
    ).json()
    assert holdings["missing"] == [] and holdings["total_base"] is not None
    assert all(c["amount"][0] != "-" for c in holdings["cash"])  # never overdrawn

    series = (await client.get("/api/portfolio/series", params={"start": "2026-06-01"})).json()[
        "points"
    ]
    assert series[-1]["day"] == TODAY.isoformat()
    assert 400_000 < float(series[-1]["value"]) < 2_000_000


async def test_seed_demo_refuses_existing_email_unless_replacing(
    db: async_sessionmaker[AsyncSession],
) -> None:
    async with db() as session:
        first = await seed_demo(session, email="demo@example.com", today=TODAY)
        await session.commit()
    async with db() as session:
        with pytest.raises(DemoExists):
            await seed_demo(session, email="demo@example.com", today=TODAY)
    async with db() as session:
        second = await seed_demo(session, email="demo@example.com", replace=True, today=TODAY)
        await session.commit()
    assert first != second
