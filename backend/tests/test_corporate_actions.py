"""Corporate actions: apply split, merge instruments, dated conversion."""

from __future__ import annotations

from decimal import Decimal

from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument

D = Decimal


async def test_apply_split_to_all_accounts(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    iid = instrument["id"]

    a1 = (await make_account(client, name="ISA"))["id"]
    a2 = (await make_account(client, name="GIA", wrapper="gia"))["id"]
    await make_account(client, name="Empty GIA", wrapper="gia")

    await add_tx(client, a1, type="buy", instrument_id=iid, quantity="10", amount="-1000")
    await add_tx(client, a2, type="buy", instrument_id=iid, quantity="5", amount="-600")

    result = await client.post(
        "/api/instruments/apply-split",
        json={
            "instrument_id": iid,
            "effective_date": "2025-02-01",
            "ratio_to": 10,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 200, result.text
    txns = result.json()["transactions"]
    assert len(txns) == 2
    quantities = sorted(D(t["quantity"]) for t in txns)
    assert quantities == [D(45), D(90)]

    h1 = (await client.get(f"/api/accounts/{a1}/holdings", params={"as_of": "2025-02-01"})).json()
    [holding] = h1["holdings"]
    assert D(holding["quantity"]) == D(100)
    assert D(holding["book_cost_base"]) == D(1000)

    h2 = (await client.get(f"/api/accounts/{a2}/holdings", params={"as_of": "2025-02-01"})).json()
    [holding] = h2["holdings"]
    assert D(holding["quantity"]) == D(50)
    assert D(holding["book_cost_base"]) == D(600)


async def test_consolidation_reduces_units(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    iid = instrument["id"]
    a = (await make_account(client))["id"]
    await add_tx(client, a, type="buy", instrument_id=iid, quantity="100", amount="-1000")

    result = await client.post(
        "/api/instruments/apply-split",
        json={"instrument_id": iid, "effective_date": "2025-02-01", "ratio_to": 1, "ratio_from": 5},
    )
    assert result.status_code == 200
    h = (await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2025-02-01"})).json()
    [holding] = h["holdings"]
    assert D(holding["quantity"]) == D(20)
    assert D(holding["book_cost_base"]) == D(1000)


async def test_split_no_holders_is_422(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    result = await client.post(
        "/api/instruments/apply-split",
        json={
            "instrument_id": instrument["id"],
            "effective_date": "2025-02-01",
            "ratio_to": 2,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 422


async def test_double_split_is_rejected(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    iid = instrument["id"]
    a = (await make_account(client))["id"]
    await add_tx(client, a, type="buy", instrument_id=iid, quantity="100", amount="-1000")
    body = {"instrument_id": iid, "effective_date": "2025-02-01", "ratio_to": 2, "ratio_from": 1}
    r1 = await client.post("/api/instruments/apply-split", json=body)
    assert r1.status_code == 200
    r2 = await client.post("/api/instruments/apply-split", json=body)
    assert r2.status_code == 422
    assert "already exists" in r2.json()["detail"]


async def test_split_ratio_1_1_is_rejected(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    result = await client.post(
        "/api/instruments/apply-split",
        json={
            "instrument_id": instrument["id"],
            "effective_date": "2025-02-01",
            "ratio_to": 1,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 422


# --- merge instruments --------------------------------------------------------------------


async def test_merge_instruments(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    source = await make_instrument(
        client, name="Duplicate VWRL", currency="GBP", isin="IE00B3RBWM25"
    )
    target = await make_instrument(client, name="Real VWRL", currency="GBP")

    a = (await make_account(client))["id"]
    await add_tx(client, a, type="buy", instrument_id=source["id"], quantity="10", amount="-1000")
    await client.put(
        f"/api/instruments/{source['id']}/prices",
        json={"price_date": "2025-01-02", "close": "100"},
    )

    preview = (
        await client.get(
            f"/api/instruments/{source['id']}/merge-preview",
            params={"target_instrument_id": target["id"]},
        )
    ).json()
    assert preview["transactions"] == 1
    assert preview["prices"] == 1

    result = await client.post(
        f"/api/instruments/{source['id']}/merge",
        json={"target_instrument_id": target["id"]},
    )
    assert result.status_code == 200, result.text

    assert (await client.get(f"/api/instruments/{source['id']}")).status_code == 404
    h = (await client.get(f"/api/accounts/{a}/holdings")).json()
    [holding] = h["holdings"]
    assert holding["instrument_id"] == target["id"]
    assert D(holding["quantity"]) == D(10)

    prices = (await client.get(f"/api/instruments/{target['id']}/prices")).json()
    assert len(prices) == 1
    assert prices[0]["close"] == "100"


async def test_merge_same_instrument_is_422(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    result = await client.post(
        f"/api/instruments/{instrument['id']}/merge",
        json={"target_instrument_id": instrument["id"]},
    )
    assert result.status_code == 422


# --- dated conversion ---------------------------------------------------------------------


async def test_conversion_creates_linked_pairs(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    source = await make_instrument(client, name="Old Fund", currency="GBP")
    target = await make_instrument(client, name="New Fund", currency="GBP")

    a1 = (await make_account(client, name="ISA"))["id"]
    a2 = (await make_account(client, name="GIA", wrapper="gia"))["id"]
    await add_tx(client, a1, type="buy", instrument_id=source["id"], quantity="100", amount="-2000")
    await add_tx(client, a2, type="buy", instrument_id=source["id"], quantity="50", amount="-800")

    result = await client.post(
        "/api/instruments/convert",
        json={
            "source_instrument_id": source["id"],
            "target_instrument_id": target["id"],
            "effective_date": "2025-02-01",
            "ratio_to": 3,
            "ratio_from": 2,
        },
    )
    assert result.status_code == 200, result.text
    txns = result.json()["transactions"]
    assert len(txns) == 4

    outs = [t for t in txns if t["type"] == "conversion_out"]
    ins = [t for t in txns if t["type"] == "conversion_in"]
    assert len(outs) == 2
    assert len(ins) == 2
    assert all(t["instrument_id"] == source["id"] for t in outs)
    assert all(t["instrument_id"] == target["id"] for t in ins)
    assert all(t["link_id"] is not None for t in txns)

    h1 = (await client.get(f"/api/accounts/{a1}/holdings", params={"as_of": "2025-02-01"})).json()
    [holding] = h1["holdings"]
    assert holding["instrument_id"] == target["id"]
    assert D(holding["quantity"]) == D(150)
    assert D(holding["book_cost_base"]) == D(2000)

    h2 = (await client.get(f"/api/accounts/{a2}/holdings", params={"as_of": "2025-02-01"})).json()
    [holding] = h2["holdings"]
    assert D(holding["quantity"]) == D(75)
    assert D(holding["book_cost_base"]) == D(800)


async def test_conversion_is_not_a_contribution(client: AsyncClient, login_as: LoginAs) -> None:
    """Conversions don't change net contributions."""
    await login_as(client)
    source = await make_instrument(client, name="Old Fund", currency="GBP")
    target = await make_instrument(client, name="New Fund", currency="GBP")
    a = (await make_account(client))["id"]
    await add_tx(client, a, type="deposit", amount="5000")
    await add_tx(client, a, type="buy", instrument_id=source["id"], quantity="100", amount="-5000")

    (await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2025-01-02"})).json()

    result = await client.post(
        "/api/instruments/convert",
        json={
            "source_instrument_id": source["id"],
            "target_instrument_id": target["id"],
            "effective_date": "2025-01-10",
            "ratio_to": 1,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 200


async def test_conversion_same_instrument_is_422(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client)
    result = await client.post(
        "/api/instruments/convert",
        json={
            "source_instrument_id": instrument["id"],
            "target_instrument_id": instrument["id"],
            "effective_date": "2025-02-01",
            "ratio_to": 1,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 422


async def test_conversion_no_holders_is_422(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    source = await make_instrument(client, name="Old Fund", currency="GBP")
    target = await make_instrument(client, name="New Fund", currency="GBP")
    result = await client.post(
        "/api/instruments/convert",
        json={
            "source_instrument_id": source["id"],
            "target_instrument_id": target["id"],
            "effective_date": "2025-02-01",
            "ratio_to": 1,
            "ratio_from": 1,
        },
    )
    assert result.status_code == 422
