from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
from fastapi import FastAPI
from fireplan.models import FxRate
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import AppFactory, JobRunner, LoginAs, login_on, make_client
from .portfolio_helpers import add_tx, make_account, make_instrument


def _ts(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, 8, tzinfo=UTC).timestamp())


def yahoo_chart(
    currency: str, closes: dict[date, float], splits: dict[date, tuple[int, int]] | None = None
) -> dict[str, Any]:
    days = sorted(closes)
    result: dict[str, Any] = {
        "meta": {"currency": currency, "gmtoffset": 0},
        "timestamp": [_ts(d) for d in days],
        "indicators": {"quote": [{"close": [closes[d] for d in days]}]},
    }
    if splits:
        result["events"] = {
            "splits": {
                str(_ts(d)): {"date": _ts(d), "numerator": n, "denominator": m}
                for d, (n, m) in splits.items()
            }
        }
    return {"chart": {"result": [result]}}


def frankfurter(request: httpx.Request) -> httpx.Response:
    assert request.url.params["quotes"]
    rows = [
        {"date": "2025-01-02", "base": "EUR", "quote": "GBP", "rate": 0.83},
        {"date": "2025-01-02", "base": "EUR", "quote": "USD", "rate": 1.03},
    ]
    return httpx.Response(200, json=rows)


async def test_fx_job_stores_ecb_rates(
    client: AsyncClient,
    login_as: LoginAs,
    jobs: JobRunner,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    account = await make_account(client)
    await add_tx(client, account["id"], type="deposit", amount="1", trade_date="2025-01-02")
    jobs.handler = frankfurter
    jobs.today = date(2025, 1, 3)
    await jobs.run("fx")
    async with db() as session:
        rates = {(r.currency, str(r.per_eur)) for r in await session.scalars(select(FxRate))}
    assert rates == {("GBP", "0.8300000000"), ("USD", "1.0300000000")}
    runs = (await client.get("/api/jobs/runs")).json()
    assert (runs[0]["task"], runs[0]["status"], runs[0]["stats"]["rates"]) == ("fx", "succeeded", 2)


async def test_fx_job_skips_non_ecb_currencies(
    client: AsyncClient,
    login_as: LoginAs,
    jobs: JobRunner,
    db: async_sessionmaker[AsyncSession],
) -> None:
    """An instrument in a currency the ECB doesn't track (e.g. KWD) must not
    cause the entire FX job to fail — the ECB currencies still get fetched."""
    await login_as(client)
    account = await make_account(client)
    await make_instrument(client, name="Gulf fund", currency="KWD")
    await add_tx(client, account["id"], type="deposit", amount="1", trade_date="2025-01-02")
    jobs.handler = frankfurter
    jobs.today = date(2025, 1, 3)
    await jobs.run("fx")
    async with db() as session:
        rates = {(r.currency, str(r.per_eur)) for r in await session.scalars(select(FxRate))}
    assert rates == {("GBP", "0.8300000000"), ("USD", "1.0300000000")}
    runs = (await client.get("/api/jobs/runs")).json()
    assert runs[0]["status"] == "succeeded"


async def test_yahoo_prices_pence_splits_and_manual_overrides(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    user = await login_as(client)
    account = await make_account(client)
    isf = await make_instrument(client, catalogue_ticker="ISF")  # GBX
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")  # GBP
    for inst in (isf, vwrl):
        await add_tx(
            client,
            account["id"],
            type="opening_position",
            instrument_id=inst["id"],
            quantity="10",
            trade_date="2025-01-06",
        )
    await client.put(
        f"/api/instruments/{vwrl['id']}/prices", json={"price_date": "2025-01-07", "close": "99"}
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["user-agent"]
        symbol = request.url.path.rsplit("/", 1)[1]
        if symbol == "ISF.L":
            return httpx.Response(200, json=yahoo_chart("GBp", {date(2025, 1, 7): 812.5}))
        assert symbol == "VWRL.L"
        # A 1:2 split on the 8th: Yahoo's earlier closes are halved; we undo that.
        return httpx.Response(
            200,
            json=yahoo_chart(
                "GBP",
                {date(2025, 1, 6): 50.0, date(2025, 1, 7): 51.0, date(2025, 1, 8): 52.0},
                splits={date(2025, 1, 8): (2, 1)},
            ),
        )

    jobs.handler = handler
    jobs.today = date(2025, 1, 8)
    await jobs.run("prices", household_id=str(user.household_id))

    isf_prices = (await client.get(f"/api/instruments/{isf['id']}/prices")).json()
    assert [(p["price_date"], p["close"], p["source"]) for p in isf_prices] == [
        ("2025-01-07", "812.5", "yahoo")
    ]
    vwrl_prices = (await client.get(f"/api/instruments/{vwrl['id']}/prices")).json()
    assert [(p["price_date"], p["close"], p["source"]) for p in vwrl_prices] == [
        ("2025-01-08", "52", "yahoo"),
        ("2025-01-07", "99", "manual"),  # never overwritten
        ("2025-01-06", "100", "yahoo"),  # un-adjusted for the split
    ]
    run = (await client.get("/api/jobs/runs")).json()[0]
    assert (run["task"], run["status"], run["stats"]) == (
        "prices",
        "succeeded",
        {"instruments": 2, "prices": 4, "failed": 0},
    )


async def test_price_errors_are_recorded_without_secrets(
    app_factory: AppFactory,
) -> None:
    app: FastAPI = app_factory(eodhd_api_key="sekrit-key-123")
    jobs = JobRunner(app)
    async with make_client(app) as client:
        user = await login_on(app, client)
        account = await make_account(client)
        usd = await make_instrument(
            client,
            name="US fund",
            currency="USD",
            symbols=[{"source": "yahoo", "symbol": "USF"}],
        )
        eod = await make_instrument(
            client,
            name="EOD fund",
            currency="GBP",
            price_source="eodhd",
            symbols=[{"source": "eodhd", "symbol": "EOD.LSE"}],
        )
        for inst in (usd, eod):
            await add_tx(
                client,
                account["id"],
                type="opening_position",
                instrument_id=inst["id"],
                quantity="1",
            )

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == "eodhd.com":
                assert request.url.params["api_token"] == "sekrit-key-123"
                return httpx.Response(500)
            return httpx.Response(200, json=yahoo_chart("EUR", {date(2025, 1, 2): 1.0}))

        jobs.handler = handler
        jobs.today = date(2025, 1, 3)
        await jobs.run("prices", household_id=str(user.household_id))
        run = (await client.get("/api/jobs/runs")).json()[0]
        assert run["status"] == "failed"
        assert run["stats"]["failed"] == 2
        # The first error is shown, with a count of the rest; never the URL or key.
        assert run["error"] in {
            "USF is quoted in EUR, but the instrument's currency is USD (+1 more)",
            "HTTP 500 from eodhd.com (+1 more)",
        }


async def test_refresh_now_queues_and_runs_everything(
    client: AsyncClient, login_as: LoginAs, jobs: JobRunner
) -> None:
    await login_as(client)
    account = await make_account(client)
    await add_tx(client, account["id"], type="deposit", amount="5", trade_date="2025-01-02")
    jobs.queue.calls.clear()
    assert (await client.post("/api/jobs/refresh")).status_code == 202
    jobs.handler = frankfurter
    jobs.today = date(2025, 1, 3)
    assert await jobs.run_pending() == ["refresh"]
    runs = (await client.get("/api/jobs/runs")).json()
    assert sorted(r["task"] for r in runs) == ["fx", "prices", "revalue"]
    assert all(r["status"] == "succeeded" for r in runs)
