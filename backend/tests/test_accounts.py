from __future__ import annotations

from fastapi import FastAPI
from httpx import AsyncClient

from .conftest import LoginAs, RecordingQueue
from .portfolio_helpers import add_tx, make_account, make_instrument, post_ok


async def test_defaults_follow_the_wrapper(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    isa = await make_account(client)
    assert (isa["kind"], isa["currency"], isa["include_in_planner"]) == ("ledger", "GBP", True)
    assert isa["owner_person_id"] is None  # joint

    pension = await make_account(client, name="Work pension", wrapper="workplace_dc")
    assert pension["kind"] == "manual"
    home = await make_account(client, name="Home", wrapper="property")
    assert (home["kind"], home["include_in_planner"]) == ("manual", False)
    usd = await make_account(client, name="US broker", wrapper="gia", currency="USD")
    assert usd["currency"] == "USD"

    names = [a["name"] for a in (await client.get("/api/accounts")).json()]
    assert names == sorted(names)


async def test_owner_and_tags(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    person = await post_ok(client, "/api/people", {"name": "Sam", "date_of_birth": "1985-02-03"})
    tag = await post_ok(client, "/api/tags", {"name": "Bridge"})
    account = await make_account(client, owner_person_id=person["id"], tag_ids=[tag["id"]])
    assert account["owner_person_id"] == person["id"]
    assert [t["name"] for t in account["tags"]] == ["Bridge"]

    # Tags are unique per household; renames and deletes reflect on accounts.
    assert (await client.post("/api/tags", json={"name": "Bridge"})).status_code == 409
    await client.patch(f"/api/tags/{tag['id']}", json={"name": "ISA bridge"})
    fetched = (await client.get(f"/api/accounts/{account['id']}")).json()
    assert [t["name"] for t in fetched["tags"]] == ["ISA bridge"]
    assert (await client.delete(f"/api/tags/{tag['id']}")).status_code == 204
    assert (await client.get(f"/api/accounts/{account['id']}")).json()["tags"] == []

    # A person who owns accounts can't be deleted until ownership moves.
    assert (await client.delete(f"/api/people/{person['id']}")).status_code == 409
    response = await client.patch(f"/api/accounts/{account['id']}", json={"owner_person_id": None})
    assert response.json()["owner_person_id"] is None
    assert (await client.delete(f"/api/people/{person['id']}")).status_code == 204


async def test_unknown_owner_or_tag_is_rejected(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    missing = "00000000-0000-0000-0000-000000000000"
    for body in ({"owner_person_id": missing}, {"tag_ids": [missing]}):
        response = await client.post("/api/accounts", json={"name": "X", "wrapper": "gia", **body})
        assert response.status_code == 422


async def test_kind_is_locked_once_there_is_data(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client)
    url = f"/api/accounts/{account['id']}"
    assert (await client.patch(url, json={"kind": "manual"})).json()["kind"] == "manual"
    assert (await client.patch(url, json={"kind": "ledger"})).json()["kind"] == "ledger"
    await add_tx(client, account["id"], type="deposit", amount="100")
    assert (await client.patch(url, json={"kind": "manual"})).status_code == 409


async def test_delete_cascades_and_triggers_revaluation(
    client: AsyncClient, login_as: LoginAs, app: FastAPI
) -> None:
    await login_as(client)
    account = await make_account(client)
    instrument = await make_instrument(client)
    await add_tx(
        client,
        account["id"],
        type="buy",
        instrument_id=instrument["id"],
        quantity="1",
        amount="-100",
    )
    queue: RecordingQueue = app.state.job_queue
    queue.calls.clear()
    assert (await client.delete(f"/api/accounts/{account['id']}")).status_code == 204
    assert queue.tasks() == ["revalue"]
    assert (await client.get(f"/api/accounts/{account['id']}")).status_code == 404
    # The instrument is no longer used, so it can be deleted.
    assert (await client.delete(f"/api/instruments/{instrument['id']}")).status_code == 204
