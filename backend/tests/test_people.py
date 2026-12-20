from __future__ import annotations

from datetime import date, timedelta

from httpx import AsyncClient

from .conftest import LoginAs


async def _create(client: AsyncClient, name: str, dob: str, **extra: object) -> dict[str, object]:
    response = await client.post("/api/people", json={"name": name, "date_of_birth": dob, **extra})
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


async def test_first_person_becomes_primary(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    first = await _create(client, "Alex", "1980-05-01")
    second = await _create(client, "Partner", "1982-07-15", tax_region="scotland")
    assert first["is_primary"] is True
    assert second["is_primary"] is False
    assert second["tax_region"] == "scotland"

    people = (await client.get("/api/people")).json()
    assert [p["name"] for p in people] == ["Alex", "Partner"]


async def test_switching_primary_moves_the_flag(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    first = await _create(client, "A", "1980-01-01")
    second = await _create(client, "B", "1981-01-01")

    response = await client.patch(f"/api/people/{second['id']}", json={"is_primary": True})
    assert response.status_code == 200
    people = {p["id"]: p["is_primary"] for p in (await client.get("/api/people")).json()}
    assert people == {first["id"]: False, second["id"]: True}


async def test_cannot_unset_primary_directly(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    first = await _create(client, "A", "1980-01-01")
    response = await client.patch(f"/api/people/{first['id']}", json={"is_primary": False})
    assert response.status_code == 409


async def test_deleting_primary_promotes_another(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    first = await _create(client, "A", "1980-01-01")
    second = await _create(client, "B", "1981-01-01")
    assert (await client.delete(f"/api/people/{first['id']}")).status_code == 204
    remaining = (await client.get("/api/people")).json()
    assert [(p["id"], p["is_primary"]) for p in remaining] == [(second["id"], True)]


async def test_update_and_get(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    person = await _create(client, "A", "1980-01-01")
    response = await client.patch(
        f"/api/people/{person['id']}", json={"name": "  Renamed  ", "date_of_birth": "1979-12-31"}
    )
    assert response.status_code == 200
    fetched = (await client.get(f"/api/people/{person['id']}")).json()
    assert fetched["name"] == "Renamed"
    assert fetched["date_of_birth"] == "1979-12-31"


async def test_date_of_birth_must_be_in_the_past(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    response = await client.post("/api/people", json={"name": "A", "date_of_birth": tomorrow})
    assert response.status_code == 422


async def test_unknown_person_is_404(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    missing = "00000000-0000-0000-0000-000000000000"
    assert (await client.get(f"/api/people/{missing}")).status_code == 404
