"""Portfolio data must never leak or be referenced across households (ADR 0005)."""

from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import JobRunner, LoginAs, create_foreign_household, make_client
from .portfolio_helpers import add_tx, make_account, make_instrument, post_ok

DAY = "2025-01-02"


async def test_portfolio_is_isolated_between_households(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
    jobs: JobRunner,
) -> None:
    await login_as(client)
    person = await post_ok(client, "/api/people", {"name": "Mine", "date_of_birth": "1980-01-01"})
    tag = await post_ok(client, "/api/tags", {"name": "Mine"})
    provider = await post_ok(client, "/api/providers", {"name": "Example Broker"})
    account = await make_account(
        client, owner_person_id=person["id"], tag_ids=[tag["id"]], provider_id=provider["id"]
    )
    manual = await make_account(client, name="Pension", wrapper="workplace_dc")
    instrument = await make_instrument(client)
    tx = await add_tx(
        client,
        account["id"],
        type="buy",
        instrument_id=instrument["id"],
        quantity="1",
        amount="-100",
    )
    valuation = (
        await client.put(
            f"/api/accounts/{manual['id']}/valuations", json={"valuation_date": DAY, "value": "5"}
        )
    ).json()
    await client.put(
        f"/api/instruments/{instrument['id']}/prices", json={"price_date": DAY, "close": "101"}
    )
    # Income this month, so the income endpoint has something to leak.
    await add_tx(client, account["id"], type="interest", amount="1", trade_date=str(date.today()))
    assert (await client.get("/api/portfolio/income")).json()["months"][-1]["total"] == "1"
    await jobs.run_pending()  # my revaluation (job run + daily valuations)

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)

        # Lists show nothing of mine.
        for url in (
            "/api/accounts",
            "/api/tags",
            "/api/providers",
            "/api/instruments",
            "/api/jobs/runs",
        ):
            assert (await intruder.get(url)).json() == [], url
        summary = (await intruder.get("/api/portfolio/summary")).json()
        assert summary["accounts"] == [] and summary["total_base"] == "0"
        assert (await intruder.get("/api/portfolio/series")).json()["points"] == []
        series = await intruder.get("/api/portfolio/series", params={"account_id": account["id"]})
        assert series.json()["points"] == []
        assert (await intruder.get("/api/portfolio/returns")).json()["periods"] == []
        for params in ({}, {"account_id": [account["id"], manual["id"]]}):
            income = (await intruder.get("/api/portfolio/income", params=params)).json()
            assert income["trailing_12m_total"] == "0", params
            assert all(m["total"] == "0" for m in income["months"]), params
            alloc = (await intruder.get("/api/portfolio/allocation", params=params)).json()
            assert alloc["total_base"] == "0" and alloc["asset_class"] == [], params
            merged = (await intruder.get("/api/portfolio/holdings", params=params)).json()
            assert merged["holdings"] == [] and merged["manual"] == [], params
            assert merged["cash"] == [] and merged["total_base"] == "0", params
        returns = await intruder.get("/api/portfolio/returns", params={"account_id": account["id"]})
        assert returns.status_code == 200 and returns.json()["periods"] == []

        # Direct access to my objects is 404.
        a, i, m = account["id"], instrument["id"], manual["id"]
        not_found = [
            ("GET", f"/api/accounts/{a}", None),
            ("PATCH", f"/api/accounts/{a}", {"name": "pwned"}),
            ("DELETE", f"/api/accounts/{a}", None),
            ("GET", f"/api/accounts/{a}/transactions", None),
            (
                "POST",
                f"/api/accounts/{a}/transactions",
                {"type": "deposit", "trade_date": DAY, "amount": "1"},
            ),
            ("GET", f"/api/accounts/{a}/holdings", None),
            ("POST", f"/api/accounts/{a}/cash-balance", {"balance_date": DAY, "balance": "1"}),
            (
                "POST",
                f"/api/accounts/{a}/fx",
                {
                    "trade_date": DAY,
                    "sell_currency": "GBP",
                    "sell_amount": "1",
                    "buy_currency": "USD",
                    "buy_amount": "1",
                },
            ),
            ("GET", f"/api/accounts/{m}/valuations", None),
            ("PUT", f"/api/accounts/{m}/valuations", {"valuation_date": DAY, "value": "1"}),
            ("DELETE", f"/api/valuations/{valuation['id']}", None),
            (
                "PUT",
                f"/api/transactions/{tx['id']}",
                {"type": "deposit", "trade_date": DAY, "amount": "1"},
            ),
            ("DELETE", f"/api/transactions/{tx['id']}", None),
            ("PATCH", f"/api/tags/{tag['id']}", {"name": "pwned"}),
            ("DELETE", f"/api/tags/{tag['id']}", None),
            ("PATCH", f"/api/providers/{provider['id']}", {"name": "pwned"}),
            ("DELETE", f"/api/providers/{provider['id']}", None),
            ("GET", f"/api/instruments/{i}", None),
            ("PATCH", f"/api/instruments/{i}", {"name": "pwned"}),
            ("DELETE", f"/api/instruments/{i}", None),
            ("GET", f"/api/instruments/{i}/prices", None),
            ("PUT", f"/api/instruments/{i}/prices", {"price_date": DAY, "close": "1"}),
            ("DELETE", f"/api/instruments/{i}/prices/{DAY}", None),
            ("GET", f"/api/instruments/{i}/merge-preview?target_instrument_id={i}", None),
            ("POST", f"/api/instruments/{i}/merge", {"target_instrument_id": i}),
        ]
        for method, url, body in not_found:
            response = await intruder.request(method, url, json=body)
            assert response.status_code == 404, (method, url, response.status_code)

        # Corporate-action endpoints with my instrument id return 404 or 422.
        split = await intruder.post(
            "/api/instruments/apply-split",
            json={"instrument_id": i, "effective_date": DAY, "ratio_to": 2, "ratio_from": 1},
        )
        assert split.status_code == 404
        their_inst = await make_instrument(
            intruder,
            name="Theirs Only",
            currency="GBP",
        )
        convert = await intruder.post(
            "/api/instruments/convert",
            json={
                "source_instrument_id": i,
                "target_instrument_id": their_inst["id"],
                "effective_date": DAY,
                "ratio_to": 1,
                "ratio_from": 1,
            },
        )
        assert convert.status_code == 404
        convert_rev = await intruder.post(
            "/api/instruments/convert",
            json={
                "source_instrument_id": their_inst["id"],
                "target_instrument_id": i,
                "effective_date": DAY,
                "ratio_to": 1,
                "ratio_from": 1,
            },
        )
        assert convert_rev.status_code == 404

        # My ids can't be smuggled into their own objects either.
        theirs = await make_account(intruder, name="Theirs")
        smuggled = [
            ("/api/accounts", {"name": "X", "wrapper": "gia", "owner_person_id": person["id"]}),
            ("/api/accounts", {"name": "X", "wrapper": "gia", "tag_ids": [tag["id"]]}),
            ("/api/accounts", {"name": "X", "wrapper": "gia", "provider_id": provider["id"]}),
            (
                f"/api/accounts/{theirs['id']}/transactions",
                {
                    "type": "buy",
                    "trade_date": DAY,
                    "instrument_id": i,
                    "quantity": "1",
                    "amount": "-1",
                },
            ),
        ]
        for url, body in smuggled:
            response = await intruder.post(url, json=body)
            assert response.status_code == 422, (url, response.text)
        repointed = await intruder.patch(
            f"/api/accounts/{theirs['id']}", json={"provider_id": provider["id"]}
        )
        assert repointed.status_code == 422
        # The same provider name in another household is fine.
        await post_ok(intruder, "/api/providers", {"name": "Example Broker"})
        transfer = await intruder.post(
            f"/api/accounts/{theirs['id']}/transfers",
            json={"trade_date": DAY, "to_account_id": a, "amount": "1"},
        )
        assert transfer.status_code == 404
        # Same symbol/ISIN in another household is fine (instruments are per household).
        await make_instrument(intruder)

    # Nothing of mine changed.
    mine = (await client.get(f"/api/accounts/{account['id']}")).json()
    assert mine["name"] == "Test ISA" and [t["name"] for t in mine["tags"]] == ["Mine"]
    assert mine["provider"]["name"] == "Example Broker"
    # The buy and this month's interest.
    assert (await client.get(f"/api/accounts/{account['id']}/transactions")).json()["total"] == 2
    prices = (await client.get(f"/api/instruments/{instrument['id']}/prices")).json()
    assert [p["close"] for p in prices] == ["101"]
    assert len((await client.get("/api/jobs/runs")).json()) == 1
