from __future__ import annotations

from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument


async def test_catalogue_fills_defaults(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    found = (await client.get("/api/catalogue/instruments", params={"q": "all-world"})).json()
    assert {e["ticker"] for e in found} == {"VWRL", "VWRP"}

    vwrl = await make_instrument(client, catalogue_ticker="VWRL")
    assert vwrl["isin"] == "IE00B3RBWM25"
    assert (vwrl["currency"], vwrl["kind"], vwrl["price_source"]) == ("GBP", "etf", "yahoo")
    assert vwrl["symbols"] == [{"source": "yahoo", "symbol": "VWRL.L"}]
    assert {a["asset_class"]: a["weight"] for a in vwrl["allocation"]} == {
        "global_equity": "0.9",
        "em_equity": "0.1",
    }

    # By ISIN, the sterling line is preferred; pence lines are GBX.
    emim = await make_instrument(client, isin="IE00BKM4GZ66")
    assert (emim["name"], emim["currency"]) == ("iShares Core MSCI EM IMI UCITS ETF (Acc)", "GBX")
    # The same ISIN on its USD line is a different instrument.
    eimi = await make_instrument(client, catalogue_ticker="EIMI")
    assert eimi["currency"] == "USD"
    duplicate = await client.post("/api/instruments", json={"catalogue_ticker": "EMIM"})
    assert duplicate.status_code == 409


async def test_custom_instrument_needs_name_and_currency(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    response = await client.post("/api/instruments", json={"isin": "GB0000000001"})
    assert response.status_code == 422
    bond = await make_instrument(
        client,
        name="Example Treasury 1% 2030",
        isin="GB0000000001",
        kind="bond",
        currency="GBP",
        coupon_rate="1",
        maturity_date="2030-01-31",
        allocation=[{"asset_class": "uk_gilts", "weight": "1"}],
    )
    assert bond["price_source"] == "manual"
    assert bond["coupon_rate"] == "1"


async def test_allocation_and_symbols_are_validated(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    base = {"name": "Mixed fund", "currency": "GBP"}
    bad_allocations = [
        [{"asset_class": "uk_equity", "weight": "0.5"}],
        [
            {"asset_class": "uk_equity", "weight": "0.5"},
            {"asset_class": "uk_equity", "weight": "0.5"},
        ],
        [{"asset_class": "uk_equity", "weight": 0.5}, {"asset_class": "cash", "weight": 0.5}],
    ]
    for allocation in bad_allocations:
        response = await client.post("/api/instruments", json={**base, "allocation": allocation})
        assert response.status_code == 422, allocation
    two_yahoo = [{"source": "yahoo", "symbol": "A.L"}, {"source": "yahoo", "symbol": "B.L"}]
    response = await client.post("/api/instruments", json={**base, "symbols": two_yahoo})
    assert response.status_code == 422

    fund = await make_instrument(
        client,
        **base,
        allocation=[
            {"asset_class": "uk_equity", "weight": "0.6"},
            {"asset_class": "uk_gilts", "weight": "0.4"},
        ],
    )
    updated = await client.patch(
        f"/api/instruments/{fund['id']}",
        json={
            "symbols": [{"source": "yahoo", "symbol": "MIX.L"}, {"source": "csv", "symbol": "MIX"}],
            "price_source": "yahoo",
            "allocation": [{"asset_class": "global_equity", "weight": "1"}],
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert [s["symbol"] for s in body["symbols"]] == ["MIX", "MIX.L"]
    assert body["allocation"] == [{"asset_class": "global_equity", "weight": "1"}]


async def test_manual_prices(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    instrument = await make_instrument(client, name="Unlisted fund", currency="GBP")
    url = f"/api/instruments/{instrument['id']}/prices"
    for day, close in (("2025-01-02", "1.5"), ("2025-01-03", "1.6"), ("2025-01-02", "1.55")):
        response = await client.put(url, json={"price_date": day, "close": close})
        assert response.status_code == 200
    prices = (await client.get(url)).json()
    assert [(p["price_date"], p["close"]) for p in prices] == [
        ("2025-01-03", "1.6"),
        ("2025-01-02", "1.55"),
    ]
    assert (
        await client.put(url, json={"price_date": "2025-01-04", "close": "0"})
    ).status_code == 422
    assert (await client.delete(f"{url}/2025-01-03")).status_code == 204
    assert len((await client.get(url)).json()) == 1


async def test_used_instrument_cannot_be_deleted(client: AsyncClient, login_as: LoginAs) -> None:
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
    assert (await client.delete(f"/api/instruments/{instrument['id']}")).status_code == 409
