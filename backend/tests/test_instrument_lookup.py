"""Online instrument lookup through the API (ADR 0009). No real network: providers are faked.
Fictional names, tickers and ISINs only."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.repositories.portfolio import InstrumentLookupsRepository
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import (
    AppFactory,
    FakeNetwork,
    LoginAs,
    create_foreign_household,
    login_on,
    make_client,
)
from .portfolio_helpers import make_account, post_ok
from .test_ajbell import EXPORT, PORTFOLIO
from .test_imports import statuses, upload

YAHOO_SEARCH_HOST = "query2.finance.yahoo.com"
YAHOO_CHART_HOST = "query1.finance.yahoo.com"
EODHD_HOST = "eodhd.com"


def quote(symbol: str, name: str, exchange: str = "LSE", kind: str = "ETF") -> dict[str, Any]:
    return {
        "symbol": symbol,
        "longname": name,
        "shortname": name[:30],
        "exchange": exchange,
        "quoteType": kind,
    }


class Providers:
    """Fake Yahoo (search + chart currency) and EODHD search. `status` overrides the HTTP status
    per host; `fail` raises an httpx error per host."""

    def __init__(
        self,
        search: dict[str, list[dict[str, Any]]] | None = None,
        currencies: dict[str, str] | None = None,
        eodhd: dict[str, list[dict[str, Any]]] | None = None,
        status: dict[str, int] | None = None,
        fail: dict[str, type[httpx.HTTPError]] | None = None,
    ) -> None:
        self.search = search or {}
        self.currencies = currencies or {}
        self.eodhd = eodhd or {}
        self.status = status or {}
        self.fail = fail or {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in self.fail:
            raise self.fail[host]("fake failure", request=request)  # type: ignore[call-arg]
        if host in self.status:
            return httpx.Response(self.status[host])
        if host == YAHOO_SEARCH_HOST:
            return httpx.Response(
                200, json={"quotes": self.search.get(request.url.params["q"], [])}
            )
        if host == YAHOO_CHART_HOST:
            symbol = request.url.path.rsplit("/", 1)[1]
            if symbol not in self.currencies:
                return httpx.Response(404)
            meta = {"currency": self.currencies[symbol], "symbol": symbol}
            return httpx.Response(200, json={"chart": {"result": [{"meta": meta}]}})
        if host == EODHD_HOST:
            assert request.url.params["api_token"] == "test-key"
            return httpx.Response(200, json=self.eodhd.get(request.url.path.rsplit("/", 1)[1], []))
        raise AssertionError(f"unexpected HTTP request to {host}")


def searched(network: FakeNetwork, host: str = YAHOO_SEARCH_HOST) -> list[str]:
    """Queries sent to a search host, in order."""
    out = []
    for r in network.requests:
        if r.url.host == host:
            out.append(
                r.url.params["q"] if host == YAHOO_SEARCH_HOST else r.url.path.rsplit("/", 1)[1]
            )
    return out


def charted(network: FakeNetwork) -> list[str]:
    """Symbols whose quote currency was checked (chart calls without a price range)."""
    return [
        r.url.path.rsplit("/", 1)[1]
        for r in network.requests
        if r.url.host == YAHOO_CHART_HOST and "period1" not in r.url.params
    ]


async def instruments_by_name(client: AsyncClient) -> dict[str, dict[str, Any]]:
    return {i["name"]: i for i in (await client.get("/api/instruments")).json()}


def symbols(instrument: dict[str, Any]) -> set[tuple[str, str]]:
    return {(s["source"], s["symbol"]) for s in instrument["symbols"]}


def allocation(instrument: dict[str, Any]) -> dict[str, str]:
    return {a["asset_class"]: a["weight"] for a in instrument["allocation"]}


EXNW_NAME = "Example New Fund UCITS ETF USD (Acc)"


async def test_holdings_file_auto_maps_a_single_exact_lse_listing(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    network.handler = Providers(
        search={
            "EXNW": [quote("EXNW.DE", EXNW_NAME, "GER"), quote("EXNW.L", EXNW_NAME)],
            "EXRB": [],
        },
        currencies={"EXNW.L": "GBp"},
    )
    preview = await upload(client, account["id"], PORTFOLIO)
    # VUSA is in the catalogue (offered as before, not looked up); EXRB isn't found online.
    assert statuses(preview) == ["unmapped", "unmapped", "new", "new"]
    assert sorted(searched(network)) == ["EXNW", "EXRB"]
    assert charted(network) == ["EXNW.L"]

    new = (await instruments_by_name(client))[EXNW_NAME]
    assert (new["currency"], new["kind"], new["price_source"], new["isin"]) == (
        "GBX",
        "etf",
        "yahoo",
        None,
    )
    assert symbols(new) == {("yahoo", "EXNW.L"), ("ajbell", "Example New Fund ETF Acc GBP")}
    assert new["allocation_guessed"] is True
    assert allocation(new) == {"global_equity": "1"}

    unmapped = {u["ticker"]: u for u in preview["unmapped"]}
    assert all(s["source"] != "online" for s in unmapped["EXRB"]["suggestions"])
    assert unmapped["EXRB"]["create_default"] is True
    assert unmapped["VUSA"]["suggestions"][0]["source"] == "catalogue"

    # The preview never calls a provider.
    network.forbid()
    again = (await client.get(f"/api/imports/{preview['batch']['id']}")).json()
    assert statuses(again) == ["unmapped", "unmapped", "new", "new"]


async def test_names_are_suggested_never_mapped_and_map_online_on_request(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    robotics = "Example Robotics UCITS ETF USD (Acc)"
    network.handler = Providers(
        search={
            "example robotics": [quote("EXRB.DE", robotics, "GER"), quote("EXRB.L", robotics)],
            "vanguard s&p 500": [quote("VUSA.L", "Vanguard S&P 500 UCITS ETF")],
        },
        currencies={"EXRB.L": "GBP"},
    )
    preview = await upload(client, account["id"], EXPORT)
    batch = preview["batch"]["id"]
    assert statuses(preview) == ["ignored", "unmapped", "unmapped", "unmapped", "error"]
    assert charted(network) == []  # nothing chosen, nothing resolved

    unmapped = {u["key"]: u for u in preview["unmapped"]}
    robo = unmapped["Example Robotics ETF USD Acc GBP"]
    [online] = [s for s in robo["suggestions"] if s["source"] == "online"]
    assert (online["provider"], online["symbol"], online["ticker"], online["exchange"]) == (
        "yahoo",
        "EXRB.L",
        "EXRB",
        "LSE",
    )
    assert (online["currency"], online["kind"], online["instrument_id"]) == (None, "etf", None)
    assert robo["create_default"] is False  # an online name match counts as a suggestion
    # The online VUSA listing is the catalogue line already suggested: not offered twice.
    vusa = unmapped["Vanguard S&P 500 UCITS ETF GBP"]["suggestions"]
    assert [s["catalogue_ticker"] for s in vusa].count("VUSA") == 1
    assert all(s["source"] != "online" for s in vusa)

    url = f"/api/imports/{batch}/mappings"
    missing = await client.post(
        url, json={"key": robo["key"], "online": {"provider": "yahoo", "symbol": "EXRX.L"}}
    )
    assert missing.status_code == 422
    preview = await post_ok(
        client,
        url,
        {"key": robo["key"], "online": {"provider": "yahoo", "symbol": "EXRB.L"}},
        status=200,
    )
    assert statuses(preview) == ["ignored", "unmapped", "unmapped", "new", "error"]
    created = (await instruments_by_name(client))[robotics]
    assert (created["currency"], created["allocation_guessed"]) == ("GBP", True)
    assert ("yahoo", "EXRB.L") in symbols(created)
    both = await client.post(
        url,
        json={"key": robo["key"], "instrument_id": created["id"], "catalogue_ticker": "VUSA"},
    )
    assert both.status_code == 422


AJBELL_NAMES = (
    "\ufeff"
    '"Date","Transaction","Description","Quantity","Price","Amount (GBP)","Reference"\n'
    '"10/01/2023","Purchase","Example Fallen Angels High Yield Corp Bond ETF USD Dist GBP",'
    '"100","£5.00","501.50","EX23F1"\n'
    '"10/01/2023","Purchase","Example Closed Fund Acc GBP","10","£2.00","21.50","EX23C1"\n'
).encode()
FALLEN = "Example Fallen Angels High Yield Corp Bond UCITS ETF USD (Dist)"


async def test_create_instruments_looks_up_first_then_falls_back_to_the_file(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    person = await post_ok(client, "/api/people", {"name": "Me", "date_of_birth": "1980-01-01"})
    account = await make_account(client, name="AJ Bell ISA", owner_person_id=person["id"])
    network.handler = Providers(
        search={"example fallen angels high yield corp bond": [quote("EXFA.L", FALLEN)]},
        currencies={"EXFA.L": "GBp"},
    )
    preview = await upload(client, account["id"], AJBELL_NAMES)
    batch = preview["batch"]["id"]
    defaults = {u["key"]: u["create_default"] for u in preview["unmapped"]}
    assert defaults == {
        "Example Fallen Angels High Yield Corp Bond ETF USD Dist GBP": False,
        "Example Closed Fund Acc GBP": True,
    }

    # One click: only what nothing resembles, created from the file with a guessed split.
    preview = await post_ok(client, f"/api/imports/{batch}/instruments", {}, status=200)
    assert statuses(preview) == ["unmapped", "new"]
    closed = (await instruments_by_name(client))["Example Closed Fund Acc GBP"]
    assert (closed["price_source"], closed["kind"], closed["allocation_guessed"]) == (
        "manual",
        "other",
        True,
    )
    assert allocation(closed) == {"global_equity": "1"}  # "Fund" in the name

    # "Create new" for the name with an online match: created from that listing.
    key = "Example Fallen Angels High Yield Corp Bond ETF USD Dist GBP"
    preview = await post_ok(client, f"/api/imports/{batch}/instruments", {"keys": [key]}, 200)
    assert statuses(preview) == ["new", "new"]
    fallen = (await instruments_by_name(client))[FALLEN]
    assert (fallen["currency"], fallen["price_source"], fallen["allocation_guessed"]) == (
        "GBX",
        "yahoo",
        True,
    )
    assert allocation(fallen) == {"corporate_bonds": "1"}
    assert symbols(fallen) == {("yahoo", "EXFA.L"), ("ajbell", key)}
    await post_ok(client, f"/api/imports/{batch}/commit", {}, status=200)
    txs = (await client.get(f"/api/accounts/{account['id']}/transactions")).json()["items"]
    assert {t["external_id"]: t["price"] for t in txs}["EX23F1"] == "500"  # £5.00 in pence

    # The planner flags pots holding instruments with guessed splits, until they're saved.
    [pot] = (await client.get("/api/planner/pots")).json()
    assert pot["allocation_guessed"] is True
    for instrument in (fallen, closed):
        await client.patch(
            f"/api/instruments/{instrument['id']}",
            json={"allocation": [{"asset_class": "corporate_bonds", "weight": "1"}]},
        )
    [pot] = (await client.get("/api/planner/pots")).json()
    assert pot["allocation_guessed"] is False


ISIN_CSV = (
    b"Date,Type,ISIN,Name,Quantity,Price,Amount,Currency\n"
    b"03/01/2025,Buy,XS0000000001,Example Dual Line Fund,10,5,50,GBP\n"
)


async def test_an_isin_with_several_lse_lines_is_suggested_not_mapped(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    account = await make_account(client)
    name = "Example Dual Line UCITS ETF"
    network.handler = Providers(
        search={"XS0000000001": [quote("EXDA.L", name), quote("EXDB.L", name + " USD")]},
        currencies={"EXDA.L": "GBP", "EXDB.L": "USD"},
    )
    preview = await upload(client, account["id"], ISIN_CSV)
    assert statuses(preview) == ["unmapped"]
    [item] = preview["unmapped"]
    assert [(s["source"], s["symbol"], s["isin"], s["score"]) for s in item["suggestions"]] == [
        ("online", "EXDA.L", "XS0000000001", 100),
        ("online", "EXDB.L", "XS0000000001", 100),
    ]
    assert item["create_default"] is True

    preview = await post_ok(client, f"/api/imports/{preview['batch']['id']}/instruments", {}, 200)
    assert statuses(preview) == ["new"]
    created = (await instruments_by_name(client))[name]
    assert (created["isin"], created["currency"]) == ("XS0000000001", "GBP")


async def test_eodhd_is_tried_first_and_supplies_isins(app_factory: AppFactory) -> None:
    app = app_factory(eodhd_api_key="test-key")
    network: FakeNetwork = app.state.network
    network.handler = Providers(
        eodhd={
            "EXNW": [
                {
                    "Code": "EXNW",
                    "Exchange": "LSE",
                    "Name": EXNW_NAME,
                    "Type": "ETF",
                    "Currency": "GBX",
                    "ISIN": "XS0000000002",
                },
                {
                    "Code": "EXNW",
                    "Exchange": "XETRA",
                    "Name": EXNW_NAME,
                    "Type": "ETF",
                    "Currency": "EUR",
                    "ISIN": "XS0000000002",
                },
            ],
        },
        search={"EXRB": []},
    )
    # EODHD refuses EXRB (e.g. plan limits): Yahoo is asked instead.
    base = network.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == EODHD_HOST and request.url.path.endswith("/EXRB"):
            return httpx.Response(402)
        return base(request)

    network.handler = handler
    async with make_client(app) as client:
        await login_on(app, client)
        account = await make_account(client, name="AJ Bell ISA")
        preview = await upload(client, account["id"], PORTFOLIO)
        assert statuses(preview) == ["unmapped", "unmapped", "new", "new"]
        assert sorted(searched(network, EODHD_HOST)) == ["EXNW", "EXRB"]
        assert searched(network) == ["EXRB"]  # Yahoo only for what EODHD didn't answer
        assert charted(network) == []  # EODHD gave the currency
        hosts = [r.url.host for r in network.requests]
        assert hosts.index(YAHOO_SEARCH_HOST) > max(
            i for i, h in enumerate(hosts) if h == EODHD_HOST
        )
        new = (await instruments_by_name(client))[EXNW_NAME]
        assert (new["isin"], new["currency"], new["price_source"]) == (
            "XS0000000002",
            "GBX",
            "yahoo",
        )
        assert {("yahoo", "EXNW.L"), ("eodhd", "EXNW.LSE")} <= symbols(new)


async def test_provider_failures_fall_back_to_the_file_and_are_not_cached(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    network.handler = Providers(status={YAHOO_SEARCH_HOST: 429})
    preview = await upload(client, account["id"], PORTFOLIO)
    assert statuses(preview) == ["unmapped", "unmapped", "unmapped", "new"]

    network.handler = Providers(fail={YAHOO_SEARCH_HOST: httpx.ReadTimeout})
    preview = await post_ok(client, f"/api/imports/{preview['batch']['id']}/instruments", {}, 200)
    assert statuses(preview) == ["new", "new", "new", "new"]
    assert searched(network).count("EXNW") == 2  # failures aren't cached
    new = (await instruments_by_name(client))["Example New Fund ETF Acc GBP"]
    assert (new["price_source"], new["kind"], new["allocation_guessed"]) == ("yahoo", "etf", True)
    assert symbols(new) == {("yahoo", "EXNW.L"), ("ajbell", "Example New Fund ETF Acc GBP")}
    assert allocation(new) == {"global_equity": "1"}


async def test_lookups_can_be_turned_off(
    client: AsyncClient, login_as: LoginAs, network: FakeNetwork
) -> None:
    await login_as(client)
    me = (await client.get("/api/me")).json()
    assert me["household"]["instrument_lookup_enabled"] is True
    response = await client.patch("/api/household", json={"instrument_lookup_enabled": False})
    assert response.json()["instrument_lookup_enabled"] is False

    network.forbid()  # any outbound call fails the test
    account = await make_account(client, name="AJ Bell ISA")
    preview = await upload(client, account["id"], EXPORT)
    assert statuses(preview) == ["ignored", "unmapped", "unmapped", "unmapped", "error"]
    assert all(s["source"] != "online" for u in preview["unmapped"] for s in u["suggestions"])
    batch = preview["batch"]["id"]
    key = "Example Robotics ETF USD Acc GBP"
    preview = await post_ok(client, f"/api/imports/{batch}/instruments", {"keys": [key]}, 200)
    assert statuses(preview) == ["ignored", "unmapped", "unmapped", "new", "error"]
    holdings = await upload(client, account["id"], PORTFOLIO)
    assert "EXNW" in {u["ticker"] for u in holdings["unmapped"]}

    online = {"provider": "yahoo", "symbol": "EXRB.L"}
    assert (await client.get("/api/instruments/lookup", params={"q": "EXRB"})).status_code == 409
    assert (await client.post("/api/instruments", json={"online": online})).status_code == 409
    mapping = await client.post(
        f"/api/imports/{batch}/mappings",
        json={"key": "Vanguard S&P 500 UCITS ETF GBP", "online": online},
    )
    assert mapping.status_code == 409
    assert network.requests == []


ROBOTICS = "Example Robotics UCITS ETF USD (Acc)"
EXRB_QUOTES = [
    quote("EXRB.DE", ROBOTICS, "GER"),
    quote("EXRB.L", ROBOTICS),
    quote("EXRBF", ROBOTICS, "PNK", "MUTUALFUND"),
]


async def test_lookup_endpoint_caches_and_creates_instruments(
    client: AsyncClient,
    login_as: LoginAs,
    network: FakeNetwork,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    network.handler = Providers(search={"EXRB": EXRB_QUOTES}, currencies={"EXRB.L": "GBp"})
    found = (await client.get("/api/instruments/lookup", params={"q": " exrb "})).json()
    assert found["query"] == "EXRB"
    assert [h["symbol"] for h in found["hits"]] == ["EXRB.L", "EXRB.DE", "EXRBF"]  # LSE first
    assert found["hits"][0]["allocation"] == [{"asset_class": "global_equity", "weight": "1"}]
    assert len(network.requests) == 1

    await client.get("/api/instruments/lookup", params={"q": "EXRB"})
    assert len(network.requests) == 1  # cached
    async with db() as session:
        await session.execute(
            text("UPDATE instrument_lookups SET fetched_at = now() - interval '31 days'")
        )
        await session.commit()
    await client.get("/api/instruments/lookup", params={"q": "EXRB"})
    assert len(network.requests) == 2  # expired after 30 days

    online = {"provider": "yahoo", "symbol": "EXRB.L"}
    created = await post_ok(client, "/api/instruments", {"online": online})
    assert (created["name"], created["currency"], created["allocation_guessed"]) == (
        ROBOTICS,
        "GBX",
        True,
    )
    assert (await client.post("/api/instruments", json={"online": online})).status_code == 409
    unknown = await client.post("/api/instruments", json={"online": {**online, "symbol": "NOPE.L"}})
    assert unknown.status_code == 422

    # Saving an allocation clears the "guessed" flag; other edits don't.
    url = f"/api/instruments/{created['id']}"
    renamed = (await client.patch(url, json={"name": "Robotics"})).json()
    assert renamed["allocation_guessed"] is True
    saved = (
        await client.patch(
            url, json={"allocation": [{"asset_class": "global_equity", "weight": "1"}]}
        )
    ).json()
    assert saved["allocation_guessed"] is False
    catalogue = await post_ok(client, "/api/instruments", {"catalogue_ticker": "VWRL"})
    assert catalogue["allocation_guessed"] is False


async def test_lookups_and_the_setting_stay_in_the_household(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    network: FakeNetwork,
    db: async_sessionmaker[AsyncSession],
) -> None:
    user = await login_as(client)
    network.handler = Providers(search={"EXRB": EXRB_QUOTES}, currencies={"EXRB.L": "GBP"})
    await client.get("/api/instruments/lookup", params={"q": "EXRB"})
    assert len(network.requests) == 1

    household, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        online = {"provider": "yahoo", "symbol": "EXRB.L"}
        # My search results aren't theirs to create from, or to read.
        assert (await intruder.post("/api/instruments", json={"online": online})).status_code == 422
        await intruder.get("/api/instruments/lookup", params={"q": "EXRB"})
        assert len(network.requests) == 2  # their own lookup, not my cache
        off = await intruder.patch("/api/household", json={"instrument_lookup_enabled": False})
        assert off.json()["instrument_lookup_enabled"] is False

    assert (await client.get("/api/household")).json()["instrument_lookup_enabled"] is True
    async with db() as session:
        mine = await InstrumentLookupsRepository(session, user.household_id).list()
        theirs = await InstrumentLookupsRepository(session, household.id).list()
        assert len(mine) == 1 and len(theirs) == 1
        assert mine[0].id != theirs[0].id
        repo = InstrumentLookupsRepository(session, household.id)
        assert len(await repo.containing("yahoo", "EXRB.L", timedelta(days=1))) == 1
