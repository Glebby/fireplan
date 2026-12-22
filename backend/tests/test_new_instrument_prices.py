"""Prices for just-created instruments, and labels for values at a trade price (issue #5).
No real network: Yahoo's chart endpoint is faked. Fictional data only."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
from httpx import AsyncClient

from .conftest import FakeNetwork, JobRunner, LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument
from .test_imports import CSV, upload
from .test_market_data import yahoo_chart

CHART_HOST = "query1.finance.yahoo.com"
TODAY = date.today()
RECENT = TODAY - timedelta(days=2)


def charts(
    closes: dict[str, tuple[str, dict[date, float]]],
) -> Callable[[httpx.Request], httpx.Response]:
    """Fake Yahoo chart endpoint: `closes` per symbol, 404 for anything else."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == CHART_HOST, f"unexpected HTTP request to {request.url.host}"
        symbol = request.url.path.rsplit("/", 1)[1]
        if symbol not in closes:
            return httpx.Response(404)
        currency, series = closes[symbol]
        return httpx.Response(200, json=yahoo_chart(currency, series))

    return handler


def price_fetches(network: FakeNetwork) -> list[str]:
    return [
        r.url.path.rsplit("/", 1)[1]
        for r in network.requests
        if r.url.host == CHART_HOST and "period1" in r.url.params
    ]


def position(preview: dict[str, Any], instrument_id: str) -> dict[str, Any]:
    positions: list[dict[str, Any]] = preview["effect"]["positions"]
    [pos] = [p for p in positions if p["instrument_id"] == instrument_id]
    return pos


async def vwrl_id(client: AsyncClient) -> str:
    instruments = (await client.get("/api/instruments")).json()
    [vwrl] = [i for i in instruments if i["isin"] == "IE00B3RBWM25"]
    return str(vwrl["id"])


async def test_created_instruments_are_priced_straight_away(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    account = await make_account(client)
    preview = await upload(client, account["id"], CSV)  # offline: nothing to price yet
    batch = preview["batch"]["id"]
    assert price_fetches(network) == []

    network.handler = charts({"VWRL.L": ("GBP", {RECENT: 110.0})})
    preview = (
        await client.post(f"/api/imports/{batch}/instruments", json={"keys": ["IE00B3RBWM25"]})
    ).json()
    vwrl = await vwrl_id(client)
    assert price_fetches(network) == ["VWRL.L"]
    pos = position(preview, vwrl)
    assert (pos["priced_by"], pos["price_date"], pos["value_after_base"]) == (
        "market",
        RECENT.isoformat(),
        "1100",  # 10 units at the market close, not the 100.50 trade price
    )
    assert not any("trade price" in w for w in preview["effect"]["warnings"])
    prices = (await client.get(f"/api/instruments/{vwrl}/prices")).json()
    assert [(p["price_date"], p["close"], p["source"]) for p in prices] == [
        (RECENT.isoformat(), "110", "yahoo")
    ]

    # An instrument with prices isn't fetched again.
    mystery = await make_instrument(client, name="Mystery plc", currency="GBP")
    await client.post(
        f"/api/imports/{batch}/mappings", json={"key": "MYSTERY", "instrument_id": mystery["id"]}
    )
    await upload(client, account["id"], CSV)
    assert price_fetches(network) == ["VWRL.L"]


async def test_values_at_a_trade_price_are_labelled(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client)
    preview = await upload(client, account["id"], CSV)
    batch = preview["batch"]["id"]
    # Offline (the default fake network): the new instrument gets no prices.
    preview = (
        await client.post(f"/api/imports/{batch}/instruments", json={"keys": ["IE00B3RBWM25"]})
    ).json()
    vwrl = await vwrl_id(client)
    pos = position(preview, vwrl)
    assert (pos["priced_by"], pos["price_date"], pos["value_after_base"]) == (
        "trade",
        "2025-01-03",
        "1005",
    )
    assert (
        "Vanguard FTSE All-World UCITS ETF (USD) Dist has no market price yet, so it's valued "
        "at its last trade price (03 Jan 2025). Prices are fetched by the next refresh."
    ) in preview["effect"]["warnings"]

    await client.post(f"/api/imports/{batch}/commit", json={"skip_invalid": True})
    holdings = (await client.get(f"/api/accounts/{account['id']}/holdings")).json()
    [holding] = holdings["holdings"]
    assert (holding["price"], holding["price_date"], holding["price_is_trade"]) == (
        "100.5",
        "2025-01-03",
        True,
    )


async def test_only_yahoo_priced_instruments_are_fetched(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    network.forbid()  # EODHD-priced and manual instruments wait for the refresh
    await make_instrument(
        client,
        name="EOD fund",
        currency="GBP",
        price_source="eodhd",
        symbols=[{"source": "eodhd", "symbol": "EXEO.LSE"}],
    )
    await make_instrument(client, name="Manual fund", currency="GBP")
    assert network.requests == []

    # A failing fetch doesn't stop the instrument being created.
    network.handler = charts({})
    created = await client.post("/api/instruments", json={"catalogue_ticker": "VWRL"})
    assert created.status_code == 201
    assert price_fetches(network) == ["VWRL.L"]


async def test_refresh_backfills_history_behind_recent_prices(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork, jobs: JobRunner
) -> None:
    user = await login_as(client)
    account = await make_account(client)
    network.handler = charts({"VWRL.L": ("GBP", {RECENT: 110.0})})
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")  # primed: recent close only
    await add_tx(
        client,
        account["id"],
        type="opening_position",
        instrument_id=vwrl["id"],
        quantity="10",
        trade_date="2025-01-06",
    )

    starts: list[date] = []

    def history(request: httpx.Request) -> httpx.Response:
        starts.append(datetime.fromtimestamp(int(request.url.params["period1"]), tz=UTC).date())
        return charts({"VWRL.L": ("GBP", {date(2025, 1, 6): 95.0, RECENT: 110.0})})(request)

    jobs.handler = history
    await jobs.run("prices", household_id=str(user.household_id))
    assert starts == [date(2024, 12, 30)]  # from the first trade, not the last stored close
    prices = (await client.get(f"/api/instruments/{vwrl['id']}/prices")).json()
    assert [p["price_date"] for p in prices] == [RECENT.isoformat(), "2025-01-06"]

    # Once the history is there, the refresh continues from the last stored close.
    await jobs.run("prices", household_id=str(user.household_id))
    assert starts[1] == RECENT - timedelta(days=5)
