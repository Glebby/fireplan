from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient

from .conftest import ALICE, BOB, LoginAs, make_client


async def test_admin_can_rename_household(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client, ALICE)
    response = await client.patch("/api/household", json={"name": "The Smiths"})
    assert response.status_code == 200
    assert (await client.get("/api/household")).json()["name"] == "The Smiths"


async def test_member_cannot_change_household_or_invite(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client, ALICE)
    async with make_client(app) as bob:
        await login_as(bob, BOB)
        assert (await bob.patch("/api/household", json={"name": "x"})).status_code == 403
        invite = await bob.post("/api/invitations", json={"email": "c@example.com"})
        assert invite.status_code == 403
        assert (await bob.get("/api/members")).status_code == 200


async def test_invitations_lifecycle(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client, ALICE)
    created = await client.post("/api/invitations", json={"email": "Carol@Example.com"})
    assert created.status_code == 201
    assert created.json()["email"] == "carol@example.com"

    duplicate = await client.post("/api/invitations", json={"email": "carol@example.com"})
    assert duplicate.status_code == 409
    existing_member = await client.post("/api/invitations", json={"email": ALICE})
    assert existing_member.status_code == 409

    invitations = (await client.get("/api/invitations")).json()
    assert len(invitations) == 1
    deleted = await client.delete(f"/api/invitations/{invitations[0]['id']}")
    assert deleted.status_code == 204
    assert (await client.get("/api/invitations")).json() == []


async def test_last_admin_cannot_be_demoted_or_deactivated(
    client: AsyncClient, login_as: LoginAs
) -> None:
    alice = await login_as(client, ALICE)
    demote = await client.patch(f"/api/members/{alice.id}", json={"role": "member"})
    assert demote.status_code == 409
    deactivate = await client.patch(f"/api/members/{alice.id}", json={"is_active": False})
    assert deactivate.status_code == 409


async def test_admin_can_promote_member(
    app: FastAPI, client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client, ALICE)
    async with make_client(app) as other:
        bob = await login_as(other, BOB)
    response = await client.patch(f"/api/members/{bob.id}", json={"role": "admin"})
    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    members = (await client.get("/api/members")).json()
    assert sorted(m["email"] for m in members) == [ALICE, BOB]
