"""Allocation breakdowns and merged holdings (/portfolio/allocation, /portfolio/holdings)."""

from __future__ import annotations

import uuid
from typing import Any

from fireplan.models import Instrument
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs
from .portfolio_helpers import add_tx, make_account, make_instrument, post_ok

Json = dict[str, Any]


def slices(group: list[Json]) -> dict[str, tuple[str, str | None]]:
    return {s["key"]: (s["value_base"], s["share"]) for s in group}


async def _household(client: AsyncClient) -> dict[str, Json]:
    person = await post_ok(client, "/api/people", {"name": "Alex", "date_of_birth": "1980-01-01"})
    provider = await post_ok(client, "/api/providers", {"name": "Example Broker"})
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")  # 90 % global, 10 % EM, GBP
    isf = await make_instrument(client, catalogue_ticker="ISF")  # UK equity, in pence
    isa = await make_account(
        client, name="ISA", owner_person_id=person["id"], provider_id=provider["id"]
    )
    gia = await make_account(client, name="GIA", wrapper="gia")  # joint, no provider
    pension = await make_account(client, name="Pension", wrapper="workplace_dc")
    home = await make_account(client, name="Home", wrapper="property")

    await add_tx(client, isa["id"], type="deposit", amount="2000")
    await add_tx(
        client, isa["id"], type="buy", instrument_id=vwrl["id"], quantity="10", amount="-1000"
    )
    await add_tx(
        client, isa["id"], type="buy", instrument_id=isf["id"], quantity="1000", amount="-800"
    )
    await add_tx(client, gia["id"], type="deposit", amount="500")
    await add_tx(
        client, gia["id"], type="buy", instrument_id=vwrl["id"], quantity="5", amount="-450"
    )
    for instrument, close in ((vwrl, "110"), (isf, "90")):  # ISF: 90p
        await client.put(
            f"/api/instruments/{instrument['id']}/prices",
            json={"price_date": "2025-01-03", "close": close},
        )
    for account, value in ((pension, "5000"), (home, "300000")):
        await client.put(
            f"/api/accounts/{account['id']}/valuations",
            json={"valuation_date": "2025-01-03", "value": value},
        )
    return {
        "person": person,
        "provider": provider,
        "vwrl": vwrl,
        "isf": isf,
        "isa": isa,
        "gia": gia,
        "pension": pension,
        "home": home,
    }


async def test_allocation_breakdowns(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    h = await _household(client)
    # ISA: 10 x 110 + 1000 x 0.90 + 200 cash = 2,200. GIA: 5 x 110 + 50 cash = 600.
    # Pension 5,000 (not broken down). Home 300,000, left out by default.
    result = (await client.get("/api/portfolio/allocation")).json()
    assert result["total_base"] == "7800"
    assert result["property_excluded_base"] == "300000"
    assert result["guessed_base"] == "0"
    assert not result["estimated"]

    assert slices(result["asset_class"]) == {
        "unclassified": ("5000", "0.641026"),
        "global_equity": ("1485", "0.190385"),  # 0.9 x 1,650
        "uk_equity": ("900", "0.115385"),
        "cash": ("250", "0.032051"),
        "em_equity": ("165", "0.021154"),
    }
    # Sorted by value, largest first.
    assert [s["key"] for s in result["asset_class"]] == [
        "unclassified",
        "global_equity",
        "uk_equity",
        "cash",
        "em_equity",
    ]
    assert slices(result["wrapper"]) == {
        "workplace_dc": ("5000", "0.641026"),
        "isa": ("2200", "0.282051"),
        "gia": ("600", "0.076923"),
    }
    assert slices(result["owner"]) == {
        "joint": ("5600", "0.717949"),
        h["person"]["id"]: ("2200", "0.282051"),
    }
    assert slices(result["provider"]) == {
        "none": ("5600", "0.717949"),
        h["provider"]["id"]: ("2200", "0.282051"),
    }
    # ISF is quoted in pence: sterling exposure.
    assert slices(result["currency"]) == {"GBP": ("7800", "1")}

    with_home = (
        await client.get("/api/portfolio/allocation", params={"include_property": "true"})
    ).json()
    assert with_home["total_base"] == "307800"
    assert with_home["property_excluded_base"] == "0"
    assert slices(with_home["asset_class"])["property"][0] == "300000"

    only_gia = (
        await client.get("/api/portfolio/allocation", params={"account_id": h["gia"]["id"]})
    ).json()
    assert slices(only_gia["asset_class"]) == {
        "global_equity": ("495", "0.825"),
        "em_equity": ("55", "0.091667"),
        "cash": ("50", "0.083333"),
    }


async def test_allocation_flags_guessed_splits(
    client: AsyncClient, login_as: LoginAs, db: async_sessionmaker[AsyncSession]
) -> None:
    await login_as(client)
    account = await make_account(client)
    fund = await make_instrument(client, name="Example Fund", kind="fund", currency="GBP")
    await client.patch(
        f"/api/instruments/{fund['id']}",
        json={"allocation": [{"asset_class": "uk_equity", "weight": "1"}]},
    )
    await add_tx(
        client, account["id"], type="buy", instrument_id=fund["id"], quantity="1", amount="-10"
    )
    result = (await client.get("/api/portfolio/allocation")).json()
    assert result["guessed_base"] == "0"  # a saved split isn't guessed
    assert slices(result["asset_class"]) == {"uk_equity": ("10", "1")}

    # As the online lookup leaves it: guessed from the name, not confirmed (ADR 0009).
    async with db() as session:
        await session.execute(
            update(Instrument)
            .where(Instrument.id == uuid.UUID(fund["id"]))
            .values(allocation_guessed=True)
        )
        await session.commit()
    result = (await client.get("/api/portfolio/allocation")).json()
    assert result["guessed_base"] == "10"
    [row] = (await client.get("/api/portfolio/holdings")).json()["holdings"]
    assert row["allocation_guessed"]


async def test_empty_allocation(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    result = (await client.get("/api/portfolio/allocation")).json()
    assert result["total_base"] == "0"
    assert result["asset_class"] == [] and result["owner"] == []


async def test_merged_holdings(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    h = await _household(client)
    result = (await client.get("/api/portfolio/holdings")).json()
    assert result["total_base"] == "307800"  # holdings list everything selected, home included
    vwrl, isf = result["holdings"]
    assert vwrl["instrument_id"] == h["vwrl"]["id"]
    assert (vwrl["quantity"], vwrl["price"], vwrl["value_base"]) == ("15", "110", "1650")
    assert (vwrl["book_cost_base"], vwrl["gain_base"]) == ("1450", "200")
    assert vwrl["isin"] == "IE00B3RBWM25" and vwrl["currency"] == "GBP"
    assert {(a["account_id"], a["quantity"], a["value_base"]) for a in vwrl["accounts"]} == {
        (h["isa"]["id"], "10", "1100"),
        (h["gia"]["id"], "5", "550"),
    }
    assert (isf["quantity"], isf["price"], isf["value_base"], isf["currency"]) == (
        "1000",
        "90",
        "900",
        "GBX",
    )
    [cash] = result["cash"]
    assert (cash["currency"], cash["amount"], cash["amount_base"]) == ("GBP", "250", "250")
    assert set(cash["account_ids"]) == {h["isa"]["id"], h["gia"]["id"]}
    assert [(m["account_id"], m["value_base"], m["asset_class"]) for m in result["manual"]] == [
        (h["home"]["id"], "300000", "property"),
        (h["pension"]["id"], "5000", "unclassified"),
    ]

    only_isa = (
        await client.get("/api/portfolio/holdings", params={"account_id": h["isa"]["id"]})
    ).json()
    assert [x["quantity"] for x in only_isa["holdings"]] == ["10", "1000"]
    assert only_isa["manual"] == []
    assert only_isa["total_base"] == "2200"


async def test_holdings_total_matches_the_summary(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    h = await _household(client)
    summary = (await client.get("/api/portfolio/summary")).json()
    merged = (await client.get("/api/portfolio/holdings")).json()
    assert merged["total_base"] == summary["total_base"]
    # include_property only applies to the allocation.
    again = (
        await client.get("/api/portfolio/holdings", params={"include_property": "false"})
    ).json()
    assert [m["account_id"] for m in again["manual"]] == [h["home"]["id"], h["pension"]["id"]]


async def test_edge_cases(client: AsyncClient, login_as: LoginAs) -> None:
    """No exchange rates are seeded, so USD can't be converted."""
    await login_as(client)
    gbp = await make_account(client, name="GBP account", wrapper="gia")
    usd_home = await make_account(client, name="US flat", wrapper="property", currency="USD")
    usd_pension = await make_account(
        client, name="US pension", wrapper="workplace_dc", currency="USD"
    )
    plain = await make_instrument(client, name="Plain Fund", kind="fund", currency="GBP")
    await client.patch(f"/api/instruments/{plain['id']}", json={"allocation": []})
    sold = await make_instrument(client, catalogue_ticker="ISF")

    await add_tx(client, gbp["id"], type="deposit", amount="100")
    await add_tx(client, gbp["id"], type="deposit", amount="50", currency="USD")
    await add_tx(
        client, gbp["id"], type="buy", instrument_id=plain["id"], quantity="1", amount="-300"
    )  # overdraws the GBP cash to -200
    await add_tx(
        client, gbp["id"], type="buy", instrument_id=sold["id"], quantity="10", amount="-5"
    )
    await add_tx(
        client, gbp["id"], type="sell", instrument_id=sold["id"], quantity="-10", amount="5"
    )
    for account in (usd_home, usd_pension):
        await client.put(
            f"/api/accounts/{account['id']}/valuations",
            json={"valuation_date": "2025-01-03", "value": "1000"},
        )

    merged = (await client.get("/api/portfolio/holdings")).json()
    # The sold position is gone; the unallocated fund is listed.
    assert [x["name"] for x in merged["holdings"]] == ["Plain Fund"]
    cash = {c["currency"]: (c["amount"], c["amount_base"]) for c in merged["cash"]}
    assert cash == {"GBP": ("-200", "-200"), "USD": ("50", None)}
    manual = {m["account_id"]: m["value_base"] for m in merged["manual"]}
    assert manual == {usd_home["id"]: None, usd_pension["id"]: None}
    assert merged["estimated"]

    alloc = (await client.get("/api/portfolio/allocation")).json()
    assert alloc["estimated"]
    # Only the GBP account converts: the fund (300, "other") and the overdraft (-200).
    assert alloc["total_base"] == "100"
    assert slices(alloc["asset_class"]) == {"other": ("300", "3"), "cash": ("-200", "-2")}
    # The unconvertible property leaves nothing to report as excluded.
    assert alloc["property_excluded_base"] == "0"

    only_cash = (
        await client.get(
            "/api/portfolio/allocation", params={"account_id": [gbp["id"]], "include_property": "1"}
        )
    ).json()
    assert only_cash["total_base"] == "100"

    # A selection whose total isn't positive has no shares.
    await add_tx(client, gbp["id"], type="withdrawal", amount="-150")
    negative = (await client.get("/api/portfolio/allocation")).json()
    assert negative["total_base"] == "-50"
    assert all(s["share"] is None for s in negative["asset_class"])


async def test_old_gaps_dont_make_today_estimated(client: AsyncClient, login_as: LoginAs) -> None:
    """A buy paid in USD with no USD rate (cost and flow unknown) but priced today in GBP:
    today's value is exact, as the summary says."""
    await login_as(client)
    account = await make_account(client)
    vwrl = await make_instrument(client, catalogue_ticker="VWRL")
    await add_tx(
        client,
        account["id"],
        type="buy",
        instrument_id=vwrl["id"],
        quantity="2",
        amount="-250",
        currency="USD",
    )
    await client.put(
        f"/api/instruments/{vwrl['id']}/prices", json={"price_date": "2025-01-03", "close": "100"}
    )
    summary = (await client.get("/api/portfolio/summary")).json()
    alloc = (await client.get("/api/portfolio/allocation")).json()
    merged = (await client.get("/api/portfolio/holdings")).json()
    assert summary["estimated"] is alloc["estimated"] is merged["estimated"] is False
    assert alloc["total_base"] == merged["total_base"] == summary["total_base"] == "200"
    # But the cost isn't known, so neither is the gain.
    [row] = merged["holdings"]
    assert row["book_cost_base"] is None and row["gain_base"] is None
    assert row["price"] == "100"

    # Sold out and bought again in GBP: the new holding's cost is known.
    await add_tx(
        client,
        account["id"],
        type="sell",
        instrument_id=vwrl["id"],
        quantity="-2",
        amount="200",
        trade_date="2025-01-03",
    )
    await add_tx(
        client,
        account["id"],
        type="buy",
        instrument_id=vwrl["id"],
        quantity="3",
        amount="-300",
        trade_date="2025-01-04",
    )
    [row] = (await client.get("/api/portfolio/holdings")).json()["holdings"]
    assert (row["book_cost_base"], row["gain_base"]) == ("300", "0")


async def test_unpriced_holding_uses_book_cost(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client)
    fund = await make_instrument(client, name="Unpriced Fund", kind="fund", currency="GBP")
    await add_tx(
        client, account["id"], type="buy", instrument_id=fund["id"], quantity="2", amount="-30"
    )
    [row] = (await client.get("/api/portfolio/holdings")).json()["holdings"]
    # No price at all (the buy has none either): valued at book cost, so no price or gain shown.
    assert row["value_base"] == "30" and row["book_cost_base"] == "30"
    assert row["price"] is None and row["gain_base"] is None
    assert row["estimated"]

    # With a trade price on the buy, that price values it (still estimated) and the gain shows.
    await add_tx(
        client,
        account["id"],
        type="buy",
        instrument_id=fund["id"],
        quantity="2",
        amount="-40",
        price="20",
        trade_date="2025-01-03",
    )
    [row] = (await client.get("/api/portfolio/holdings")).json()["holdings"]
    assert (row["price"], row["value_base"], row["gain_base"]) == ("20", "80", "10")
    assert row["estimated"]
