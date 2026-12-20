"""Households must never see or touch each other's data (ADR 0005)."""

from __future__ import annotations

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, create_foreign_household, make_client


async def test_people_are_isolated_between_households(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    mine = (
        await client.post("/api/people", json={"name": "Mine", "date_of_birth": "1980-01-01"})
    ).json()

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        theirs = (
            await intruder.post(
                "/api/people", json={"name": "Theirs", "date_of_birth": "1970-01-01"}
            )
        ).json()

        # The intruder sees only their own person...
        assert [p["name"] for p in (await intruder.get("/api/people")).json()] == ["Theirs"]
        # ...and cannot read, modify or delete mine.
        url = f"/api/people/{mine['id']}"
        assert (await intruder.get(url)).status_code == 404
        assert (await intruder.patch(url, json={"name": "pwned"})).status_code == 404
        assert (await intruder.delete(url)).status_code == 404
        # Their primary person is independent of mine.
        assert theirs["is_primary"] is True

    me = (await client.get(f"/api/people/{mine['id']}")).json()
    assert me["name"] == "Mine"
    assert [p["name"] for p in (await client.get("/api/people")).json()] == ["Mine"]


async def test_members_and_invitations_are_isolated(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    alice = await login_as(client)
    await client.post("/api/invitations", json={"email": "friend@example.com"})
    invitation_id = (await client.get("/api/invitations")).json()[0]["id"]

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        members = (await intruder.get("/api/members")).json()
        assert [m["email"] for m in members] == ["mallory@example.com"]
        assert (await intruder.get("/api/invitations")).json() == []
        assert (await intruder.delete(f"/api/invitations/{invitation_id}")).status_code == 404
        promote = await intruder.patch(f"/api/members/{alice.id}", json={"is_active": False})
        assert promote.status_code == 404
        assert (await intruder.get("/api/household")).json()["name"] == "Other household"
