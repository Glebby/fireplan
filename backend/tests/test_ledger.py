from __future__ import annotations

from datetime import date

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import JobRunner, LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument, post_ok, seed_fx


async def test_signs_are_validated(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client)
    instrument = await make_instrument(client)
    url = f"/api/accounts/{account['id']}/transactions"
    bad = [
        {"type": "buy", "instrument_id": instrument["id"], "quantity": "10", "amount": "100"},
        {"type": "buy", "quantity": "10", "amount": "-100"},
        {"type": "deposit", "amount": "-5"},
        {"type": "deposit", "amount": 5.5},  # floats are refused: money is a string
        {"type": "fx", "amount": "-5"},  # FX goes through /fx
        {"type": "deposit", "amount": "1.0000001"},  # more than 6 decimal places
    ]
    for body in bad:
        response = await client.post(url, json={"trade_date": "2025-01-02", **body})
        assert response.status_code == 422, body


async def test_holdings_from_buys_sells_and_income(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    account = await make_account(client)
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")
    isf = await make_instrument(client, catalogue_ticker="ISF")  # quoted in pence
    aid = account["id"]
    await add_tx(client, aid, type="deposit", amount="10000")
    await add_tx(
        client,
        aid,
        type="buy",
        instrument_id=vwrl["id"],
        quantity="40",
        amount="-4000.5",
        price="100",
    )
    await add_tx(
        client,
        aid,
        type="buy",
        instrument_id=isf["id"],
        quantity="1000",
        amount="-800",
        price="80",
    )
    await add_tx(
        client,
        aid,
        type="sell",
        instrument_id=vwrl["id"],
        quantity="-10",
        amount="1100",
        trade_date="2025-02-03",
    )
    await add_tx(client, aid, type="dividend", instrument_id=vwrl["id"], amount="12.34")
    await add_tx(client, aid, type="fee", amount="-4.99")

    for price_date, close in (("2025-02-03", "110"), ("2025-03-03", "120")):
        await client.put(
            f"/api/instruments/{vwrl['id']}/prices",
            json={"price_date": price_date, "close": close},
        )
    await client.put(
        f"/api/instruments/{isf['id']}/prices", json={"price_date": "2025-03-03", "close": "85"}
    )

    holdings = (
        await client.get(f"/api/accounts/{aid}/holdings", params={"as_of": "2025-03-31"})
    ).json()
    by_id = {h["instrument_id"]: h for h in holdings["holdings"]}
    assert by_id[vwrl["id"]]["quantity"] == "30"
    assert by_id[vwrl["id"]]["value_base"] == "3600"
    assert by_id[vwrl["id"]]["book_cost_base"] == "3000.375"  # 4000.50 x 30/40
    assert by_id[isf["id"]]["value"] == "85000"  # pence
    assert by_id[isf["id"]]["value_base"] == "850"
    # 10000 - 4000.5 - 800 + 1100 + 12.34 - 4.99
    assert holdings["cash"] == [{"currency": "GBP", "amount": "6306.85", "amount_base": "6306.85"}]
    assert holdings["total_base"] == "10756.85"
    assert holdings["missing"] == []

    # Before the ISF price existed, its trade price (80p) is used.
    early = (
        await client.get(f"/api/accounts/{aid}/holdings", params={"as_of": "2025-01-31"})
    ).json()
    assert {h["instrument_id"]: h["value_base"] for h in early["holdings"]}[isf["id"]] == "800"
    await seed_fx(db, {"GBP": "0.8"})  # unrelated; just exercises the FX lookup path

    page = (await client.get(f"/api/accounts/{aid}/transactions", params={"limit": 2})).json()
    assert page["total"] == 6
    assert page["items"][0]["trade_date"] == "2025-02-03"


async def test_derived_values_are_rounded_not_rejected(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    """Average cost and FX conversions carry more than 6 places; responses round them."""
    await login_as(client)
    account = await make_account(client, wrapper="gia")
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")
    aid = account["id"]
    await add_tx(client, aid, type="deposit", amount="1000")
    await add_tx(
        client, aid, type="buy", instrument_id=vwrl["id"], quantity="3", amount="-100", price="33"
    )
    await add_tx(client, aid, type="sell", instrument_id=vwrl["id"], quantity="-1", amount="40")
    await post_ok(
        client,
        f"/api/accounts/{aid}/fx",
        {
            "trade_date": "2025-01-02",
            "sell_currency": "GBP",
            "sell_amount": "100",
            "buy_currency": "USD",
            "buy_amount": "130",
        },
    )
    await seed_fx(db, {"GBP": "0.83", "USD": "1.07"})  # USD->GBP = 0.775700934579...

    response = await client.get(f"/api/accounts/{aid}/holdings", params={"as_of": "2025-01-05"})
    assert response.status_code == 200
    holdings = response.json()
    assert holdings["holdings"][0]["book_cost_base"] == "66.666667"  # 100 x 2/3
    usd = next(c for c in holdings["cash"] if c["currency"] == "USD")
    assert usd["amount_base"] == "100.841121"  # 130 x 0.83 / 1.07
    summary = await client.get("/api/portfolio/summary")
    assert summary.status_code == 200


async def test_foreign_cash_needs_fx_and_conversion_has_two_legs(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    account = await make_account(client, wrapper="gia")
    aid = account["id"]
    await add_tx(client, aid, type="deposit", amount="1000")
    legs = await post_ok(
        client,
        f"/api/accounts/{aid}/fx",
        {
            "trade_date": "2025-01-02",
            "sell_currency": "GBP",
            "sell_amount": "800",
            "buy_currency": "USD",
            "buy_amount": "1000",
        },
    )
    assert [(t["currency"], t["amount"]) for t in legs] == [("GBP", "-800"), ("USD", "1000")]
    assert legs[0]["link_id"] == legs[1]["link_id"]

    url = f"/api/accounts/{aid}/holdings"
    no_fx = (await client.get(url, params={"as_of": "2025-01-05"})).json()
    assert no_fx["total_base"] is None
    assert no_fx["missing"] == ["No exchange rate for USD"]

    await seed_fx(db, {"GBP": "0.8", "USD": "1.0"})
    with_fx = (await client.get(url, params={"as_of": "2025-01-05"})).json()
    assert with_fx["total_base"] == "1000"  # 200 GBP + 1000 USD x 0.8

    # A linked leg can't be edited alone; deleting one leg deletes both.
    put = await client.put(
        f"/api/transactions/{legs[0]['id']}",
        json={"type": "deposit", "trade_date": "2025-01-02", "amount": "1"},
    )
    assert put.status_code == 409
    assert (await client.delete(f"/api/transactions/{legs[0]['id']}")).status_code == 204
    assert (await client.get(f"/api/accounts/{aid}/transactions")).json()["total"] == 1


async def test_transfer_of_units_between_accounts(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    gia = await make_account(client, name="GIA", wrapper="gia")
    isa = await make_account(client, name="ISA", wrapper="isa")
    vwrl = await make_instrument(client)
    await add_tx(
        client,
        gia["id"],
        type="opening_position",
        instrument_id=vwrl["id"],
        quantity="20",
        book_cost="2000",
    )
    legs = await post_ok(
        client,
        f"/api/accounts/{gia['id']}/transfers",
        {
            "trade_date": "2025-01-03",
            "to_account_id": isa["id"],
            "instrument_id": vwrl["id"],
            "quantity": "5",
            "book_cost": "500",
        },
    )
    assert [(t["type"], t["quantity"]) for t in legs] == [
        ("transfer_out", "-5"),
        ("transfer_in", "5"),
    ]
    gia_h = (await client.get(f"/api/accounts/{gia['id']}/holdings")).json()["holdings"]
    isa_h = (await client.get(f"/api/accounts/{isa['id']}/holdings")).json()["holdings"]
    assert gia_h[0]["quantity"] == "15" and gia_h[0]["book_cost_base"] == "1500"
    assert isa_h[0]["quantity"] == "5" and isa_h[0]["book_cost_base"] == "500"

    same = await client.post(
        f"/api/accounts/{gia['id']}/transfers",
        json={"trade_date": "2025-01-03", "to_account_id": gia["id"], "amount": "1"},
    )
    assert same.status_code == 422


async def test_external_ids_are_unique_per_account(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client)
    await add_tx(client, account["id"], type="deposit", amount="1", external_id="T-1")
    response = await client.post(
        f"/api/accounts/{account['id']}/transactions",
        json={"trade_date": "2025-01-02", "type": "deposit", "amount": "2", "external_id": "T-1"},
    )
    assert response.status_code == 409
    other = await make_account(client, name="Other")
    await add_tx(client, other["id"], type="deposit", amount="1", external_id="T-1")


async def test_manual_accounts_take_valuations_only(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    pension = await make_account(client, name="Workplace", wrapper="workplace_dc")
    pid = pension["id"]
    response = await client.post(
        f"/api/accounts/{pid}/transactions",
        json={"trade_date": "2025-01-02", "type": "deposit", "amount": "1"},
    )
    assert response.status_code == 422

    url = f"/api/accounts/{pid}/valuations"
    for day, value in (("2025-01-31", "50000"), ("2025-06-30", "54000"), ("2025-01-31", "51000")):
        assert (
            await client.put(url, json={"valuation_date": day, "value": value})
        ).status_code == 200
    vals = (await client.get(url)).json()
    assert [(v["valuation_date"], v["value"]) for v in vals] == [
        ("2025-06-30", "54000"),
        ("2025-01-31", "51000"),
    ]
    holdings = (
        await client.get(f"/api/accounts/{pid}/holdings", params={"as_of": "2025-03-01"})
    ).json()
    assert holdings["total_base"] == "51000"

    isa = await make_account(client)
    bad = await client.put(
        f"/api/accounts/{isa['id']}/valuations", json={"valuation_date": "2025-01-01", "value": "1"}
    )
    assert bad.status_code == 422
    assert (await client.delete(f"/api/valuations/{vals[0]['id']}")).status_code == 204


async def test_summary_and_materialised_series(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    isa = await make_account(client)
    home = await make_account(client, name="Home", wrapper="property")
    await add_tx(client, isa["id"], type="deposit", amount="1000", trade_date="2025-01-01")
    await add_tx(client, isa["id"], type="interest", amount="10", trade_date="2025-01-03")
    await client.put(
        f"/api/accounts/{home['id']}/valuations",
        json={"valuation_date": "2025-01-02", "value": "300000"},
    )

    summary = (await client.get("/api/portfolio/summary")).json()
    assert summary["total_base"] == "301010"
    assert summary["valuations_updated_at"] is None

    jobs.today = date(2025, 1, 4)
    assert await jobs.run_pending() == ["revalue"]  # coalesced from three triggers

    series = (await client.get("/api/portfolio/series")).json()
    points = [(p["day"], p["value"], p["net_contributions"]) for p in series["points"]]
    assert points == [
        ("2025-01-01", "1000", "1000"),
        ("2025-01-02", "301000", "301000"),
        ("2025-01-03", "301010", "301000"),
        ("2025-01-04", "301010", "301000"),
    ]
    only_isa = (
        await client.get(
            "/api/portfolio/series", params={"account_id": isa["id"], "start": "2025-01-03"}
        )
    ).json()
    assert [p["value"] for p in only_isa["points"]] == ["1010", "1010"]

    returns = (await client.get("/api/portfolio/returns", params={"account_id": isa["id"]})).json()
    assert returns["base_currency"] == "GBP"
    # Four days of history, starting on 1 January: year to date and since inception coincide.
    ytd, since_start = returns["periods"]
    assert ytd == {**since_start, "period": "ytd"}
    assert since_start == {
        "period": "all",
        "start": "2025-01-01",
        "end": "2025-01-04",
        "start_value": "0",
        "end_value": "1010",
        "net_flows": "1000",
        "gain": "10",
        "twr": "0.01",
        "mwr": "0.01",
        "annualised": False,
        "estimated": False,
    }

    runs = (await client.get("/api/jobs/runs")).json()
    assert [(r["task"], r["status"]) for r in runs] == [("revalue", "succeeded")]
    assert runs[0]["stats"] == {"accounts": 2, "rows": 7, "estimated_accounts": 0}
    assert (await client.get("/api/portfolio/summary")).json()["valuations_updated_at"]
