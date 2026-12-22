"""AJ Bell transaction-history import and trades-only (untracked cash) accounts. Fictional data."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.portfolio import brokers, matching
from fireplan.portfolio.brokers import ajbell, ajbell_portfolio
from fireplan.portfolio.importing import ImportSource, read_table
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, create_foreign_household, make_client
from .portfolio_helpers import make_account, make_instrument, post_ok
from .test_imports import statuses, upload

# Same layout as the real export: BOM, quoted cells, newest first, unsigned GBP amounts with
# dealing charges included, "£" prices, ERI rows with zero quantity.
EXPORT = (
    "\ufeff"
    '"Date","Transaction","Description","Quantity","Price","Amount (GBP)","Reference"\n'
    '"30/11/2024","ERI Distribution","Example Robotics ETF USD Acc GBP","0","","1.25","EX24#1"\n'
    '"15/03/2024","Sale","Vanguard S&P 500 UCITS ETF GBP","40","£80.50","3210.05","EX24S1"\n'
    '"10/01/2023","Purchase","Vanguard S&P 500 UCITS ETF GBP","100","£70.00","7009.95","EX23P1"\n'
    '"10/01/2023","Purchase","Example Robotics ETF USD Acc GBP","200","£5.00","1001.50","EX23P2"\n'
    '"09/01/2023","Corporate Thing","Example Robotics ETF USD Acc GBP","1","","0","EX23X1"\n'
).encode()


def test_detects_and_parses_the_export() -> None:
    headers, rows = read_table(EXPORT)
    assert brokers.detect(headers) is ImportSource.AJBELL
    assert brokers.detect(["Date", "Type", "Amount"]) is ImportSource.GENERIC_CSV

    parsed = ajbell.parse(headers, rows)
    eri, sale, buy = parsed[0], parsed[1], parsed[2]
    assert eri.ignored and eri.error is None
    assert (sale.data["type"], sale.data["quantity"], sale.data["amount"]) == (
        "sell",
        "-40",
        "3210.05",
    )
    assert (buy.data["type"], buy.data["quantity"], buy.data["amount"]) == (
        "buy",
        "100",
        "-7009.95",
    )
    assert (buy.data["trade_date"], buy.data["price"], buy.data["currency"]) == (
        "2023-01-10",
        "70",
        "GBP",
    )
    assert buy.data["name"] == "Vanguard S&P 500 UCITS ETF GBP"
    assert buy.data["external_id"] == "EX23P1"
    assert parsed[4].error == "unknown AJ Bell transaction type 'Corporate Thing'"


def test_name_suggestions_prefer_the_right_line_and_share_class() -> None:
    candidates = [
        matching.Candidate("Vanguard S&P 500 UCITS ETF (USD) Dist", "GBP", catalogue_ticker="VUSA"),
        matching.Candidate(
            "iShares Core S&P 500 UCITS ETF USD (Acc)", "GBX", catalogue_ticker="CSP1"
        ),
        matching.Candidate(
            "iShares Core S&P 500 UCITS ETF USD (Acc)", "USD", catalogue_ticker="CSPX"
        ),
        matching.Candidate(
            "Vanguard FTSE All-World UCITS ETF (USD) Acc", "GBP", catalogue_ticker="VWRP"
        ),
    ]
    best = matching.suggest("Vanguard S&P 500 UCITS ETF GBP", candidates)
    assert best[0].candidate.catalogue_ticker == "VUSA"

    acc = matching.suggest("iShares Core S&P 500 ETF USD Acc GBP", candidates)
    assert acc[0].candidate.catalogue_ticker == "CSP1"  # sterling line beats the USD one
    assert matching.suggest("Something Else Entirely", candidates) == []


async def test_ajbell_import_into_a_trades_only_isa(client: AsyncClient, login_as: LoginAs) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    preview = await upload(client, account["id"], EXPORT)
    batch = preview["batch"]["id"]
    assert preview["batch"]["source"] == "ajbell"
    assert preview["missing_fields"] == []
    assert statuses(preview) == ["ignored", "unmapped", "unmapped", "unmapped", "error"]
    assert preview["batch"]["counts"]["ignored"] == 1
    unmapped = {u["key"]: u for u in preview["unmapped"]}
    assert set(unmapped) == {"Vanguard S&P 500 UCITS ETF GBP", "Example Robotics ETF USD Acc GBP"}
    vusa = unmapped["Vanguard S&P 500 UCITS ETF GBP"]["suggestions"][0]
    assert (vusa["catalogue_ticker"], vusa["instrument_id"]) == ("VUSA", None)

    # Map one name to a catalogue line (creates the instrument), the other to my own instrument.
    preview = await post_ok(
        client,
        f"/api/imports/{batch}/mappings",
        {"key": "Vanguard S&P 500 UCITS ETF GBP", "catalogue_ticker": "VUSA"},
        status=200,
    )
    robotics = await make_instrument(client, name="Example Robotics ETF", currency="GBX")
    preview = await post_ok(
        client,
        f"/api/imports/{batch}/mappings",
        {"key": "Example Robotics ETF USD Acc GBP", "instrument_id": robotics["id"]},
        status=200,
    )
    assert statuses(preview) == ["ignored", "new", "new", "new", "error"]

    url = f"/api/imports/{batch}/commit"
    committed = await post_ok(client, url, {"skip_invalid": True}, status=200)
    assert committed["created"] == 3

    txs = (await client.get(f"/api/accounts/{account['id']}/transactions")).json()["items"]
    prices = {t["external_id"]: t["price"] for t in txs}
    assert prices["EX23P1"] == "70"  # VUSA is quoted in GBP
    assert prices["EX23P2"] == "500"  # £5.00 in pence for the GBX line

    # No cash events: cash isn't tracked, the sale proceeds left the account.
    holdings = (
        await client.get(f"/api/accounts/{account['id']}/holdings", params={"as_of": "2024-12-31"})
    ).json()
    assert holdings["cash"] == [] and holdings["cash_tracked_from"] is None
    assert sorted(h["quantity"] for h in holdings["holdings"]) == ["200", "60"]

    # Re-importing finds every row already there (by AJ Bell reference); mappings are remembered.
    again = await upload(client, account["id"], EXPORT)
    assert statuses(again) == ["ignored", "duplicate", "duplicate", "duplicate", "error"]


async def test_preview_shows_the_account_value_before_and_after(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    a = account["id"]
    preview = await upload(client, a, EXPORT)
    batch = preview["batch"]["id"]
    effect = preview["effect"]
    assert Decimal(effect["value_before"]) == Decimal(effect["value_after"]) == 0
    assert "4 rows with errors or unmapped instruments aren't included." in effect["warnings"]

    await post_ok(
        client,
        f"/api/imports/{batch}/mappings",
        {"key": "Vanguard S&P 500 UCITS ETF GBP", "catalogue_ticker": "VUSA"},
        status=200,
    )
    robotics = await make_instrument(client, name="Example Robotics ETF", currency="GBX")
    preview = await post_ok(
        client,
        f"/api/imports/{batch}/mappings",
        {"key": "Example Robotics ETF USD Acc GBP", "instrument_id": robotics["id"]},
        status=200,
    )
    effect = preview["effect"]
    # No prices yet: valued at the last trade prices. 60 at £80.50 + 200 at 500p.
    assert Decimal(effect["value_after"]) == Decimal("5830")
    assert effect["estimated"] is True
    assert effect["cash_after"] == [] and effect["cash_tracked_from_after"] is None
    by_id = {p["instrument_id"]: p for p in effect["positions"]}
    assert Decimal(by_id[robotics["id"]]["quantity_after"]) == 200
    assert Decimal(by_id[robotics["id"]]["value_after_base"]) == 1000
    assert by_id[robotics["id"]]["priced_by"] == "trade"
    assert effect["warnings"][0] == "1 row with errors or unmapped instruments aren't included."
    assert sorted(w.split(" has ")[0] for w in effect["warnings"][1:]) == [
        "Example Robotics ETF",
        "Vanguard S&P 500 UCITS ETF (USD) Dist",
    ]
    assert all("valued at its last trade price" in w for w in effect["warnings"][1:])

    # With a deposit the account tracks cash, and the trades overdraw it.
    await post_ok(
        client,
        f"/api/accounts/{a}/transactions",
        {"type": "deposit", "trade_date": "2023-01-01", "amount": "1000"},
    )
    effect = (await client.get(f"/api/imports/{batch}")).json()["effect"]
    assert Decimal(effect["value_before"]) == 1000
    assert [(c["currency"], Decimal(c["amount"])) for c in effect["cash_after"]] == [
        ("GBP", Decimal("-3801.40"))
    ]
    assert effect["cash_tracked_from_after"] == "2023-01-01"
    assert any("GBP cash would be negative" in w for w in effect["warnings"])

    await post_ok(client, f"/api/imports/{batch}/commit", {"skip_invalid": True}, status=200)
    assert (await client.get(f"/api/imports/{batch}")).json()["effect"] is None


# The holdings ("portfolio") export: Windows-1252 with "£" in headers, " (LSE:TICKER)" after the
# same names as the transaction history, and a cash line.
PORTFOLIO = (
    '"Investment","Quantity","Price","Value (£)","Cost (£)","Change (£)","Change (%)",'
    '"Price +/- today (%)","Valuation currency","Market currency","Exchange rate","Date","Time",'
    '"Portfolio","Ticker"\n'
    '"Vanguard S&P 500 UCITS ETF GBP (LSE:VUSA)","60","85.00","5,100.00","4,205.97","894.03",'
    '"21.26","0.5","GBP","GBP","1","20-Dec-26","18:00","ISA","VUSA"\n'
    '"Example Robotics ETF USD Acc GBP (LSE:EXRB)","250","6.00","1,500.00","1,251.50","248.50",'
    '"19.86","-1.2","GBP","GBP","1","20-Dec-26","18:00","ISA","EXRB"\n'
    '"Example New Fund ETF Acc GBP (LSE:EXNW)","10","12.50","125.00","120.00","5.00","4.17",'
    '"0.1","GBP","GBP","1","20-Dec-26","18:00","ISA","EXNW"\n'
    '"Cash GBP","-12.34","1","-12.34","-12.34","0","0","0","GBP","GBP","1","20-Dec-26","18:00",'
    '"ISA"\n'
).encode("cp1252")


def test_parses_the_portfolio_export_and_repeated_headers() -> None:
    headers, rows = read_table(PORTFOLIO)
    assert brokers.detect(headers) is ImportSource.AJBELL_PORTFOLIO
    parsed = ajbell_portfolio.parse(headers, rows)
    vusa, cash = parsed[0].data, parsed[3].data
    assert (vusa["snapshot"], vusa["name"], vusa["ticker"], vusa["exchange"]) == (
        "holding",
        "Vanguard S&P 500 UCITS ETF GBP",
        "VUSA",
        "LSE",
    )
    assert (vusa["quantity"], vusa["price"], vusa["book_cost"], vusa["trade_date"]) == (
        "60",
        "85",
        "4205.97",
        "2026-12-20",
    )
    assert (cash["snapshot"], cash["currency"], cash["amount"]) == ("cash", "GBP", "-12.34")

    # Two exports pasted together: the second header line is skipped, not an error.
    text = EXPORT.decode()
    joined = (text + text.splitlines()[0].lstrip("\ufeff") + "\n" + text.splitlines()[2]).encode()
    headers, rows = read_table(joined)
    repeated = ajbell.parse(headers, rows)[5]
    assert repeated.ignored and "Repeated header" in repeated.ignored and repeated.error is None


async def test_holdings_file_reconciles_units_cash_and_prices(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client, name="AJ Bell ISA")
    a = account["id"]
    trades = (await upload(client, a, EXPORT))["batch"]["id"]

    # Uploaded while the transaction import is still staged: warned about double counting.
    early = await upload(client, a, PORTFOLIO)
    assert early["batch"]["source"] == "ajbell_portfolio"
    assert any("not committed yet" in w for w in early["effect"]["warnings"])
    assert (await client.delete(f"/api/imports/{early['batch']['id']}")).status_code == 204

    # Transactions: VUSA from the catalogue, the robotics fund created from its name.
    await post_ok(
        client,
        f"/api/imports/{trades}/mappings",
        {"key": "Vanguard S&P 500 UCITS ETF GBP", "catalogue_ticker": "VUSA"},
        status=200,
    )
    preview = await post_ok(
        client,
        f"/api/imports/{trades}/instruments",
        {"keys": ["Example Robotics ETF USD Acc GBP"]},
        status=200,
    )
    assert preview["unmapped"] == []
    await post_ok(client, f"/api/imports/{trades}/commit", {"skip_invalid": True}, status=200)
    instruments = {i["name"]: i for i in (await client.get("/api/instruments")).json()}
    robotics = instruments["Example Robotics ETF USD Acc GBP"]
    assert (robotics["currency"], robotics["kind"], robotics["price_source"]) == (
        "GBP",
        "etf",
        "manual",
    )

    # Holdings: VUSA matches, 50 robotics units are missing, a new fund, and cash.
    preview = await upload(client, a, PORTFOLIO)
    batch = preview["batch"]["id"]
    assert statuses(preview) == ["duplicate", "new", "unmapped", "new"]
    assert preview["rows"][1]["message"] == (
        "fireplan has 200 units on 20 Dec 2026: adds 50 (opening position)"
    )
    assert preview["rows"][3]["message"] == "Sets GBP cash to -12.34 (fireplan: not tracked)"
    [new_fund] = preview["unmapped"]
    assert (new_fund["ticker"], new_fund["create_default"]) == ("EXNW", True)
    assert {m["key"] for m in preview["mapped"]} == {
        "Vanguard S&P 500 UCITS ETF GBP",
        "Example Robotics ETF USD Acc GBP",
    }

    preview = await post_ok(client, f"/api/imports/{batch}/instruments", {}, status=200)
    assert statuses(preview) == ["duplicate", "new", "new", "new"]
    committed = await post_ok(client, f"/api/imports/{batch}/commit", {}, status=200)
    assert (committed["created"], committed["prices_recorded"]) == (3, 1)

    instruments = {i["name"]: i for i in (await client.get("/api/instruments")).json()}
    new = instruments["Example New Fund ETF Acc GBP"]
    assert new["price_source"] == "yahoo"
    assert {"source": "yahoo", "symbol": "EXNW.L"} in [
        {"source": s["source"], "symbol": s["symbol"]} for s in new["symbols"]
    ]
    holdings = (
        await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2026-12-20"})
    ).json()
    units = {h["instrument_id"]: Decimal(h["quantity"]) for h in holdings["holdings"]}
    assert units[robotics["id"]] == 250 and units[new["id"]] == 10
    assert [(c["currency"], c["amount"]) for c in holdings["cash"]] == [("GBP", "-12.34")]
    assert holdings["cash_tracked_from"] == "2026-12-20"
    prices = (await client.get(f"/api/instruments/{robotics['id']}/prices")).json()
    assert [(p["price_date"], p["close"]) for p in prices] == [("2026-12-20", "6")]
    txs = (await client.get(f"/api/accounts/{a}/transactions")).json()["items"]
    opening = next(t for t in txs if t["instrument_id"] == new["id"])
    assert (opening["type"], opening["price"], opening["book_cost"]) == (
        "opening_position",
        "12.5",
        "120",
    )

    # The same file again: everything matches.
    again = await upload(client, a, PORTFOLIO)
    assert statuses(again) == ["duplicate", "duplicate", "duplicate", "duplicate"]


async def test_mismatched_prices_flag_a_wrong_mapping_which_can_be_changed(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client)
    preview = await upload(client, account["id"], EXPORT)
    batch = preview["batch"]["id"]
    url = f"/api/imports/{batch}/mappings"
    for key in ("Vanguard S&P 500 UCITS ETF GBP", "Example Robotics ETF USD Acc GBP"):
        preview = await post_ok(client, url, {"key": key, "catalogue_ticker": "VUSA"}, status=200)
    mapped = {m["key"]: m for m in preview["mapped"]}
    assert mapped["Example Robotics ETF USD Acc GBP"]["remembered"] is True
    warning = mapped["Example Robotics ETF USD Acc GBP"]["warning"]
    assert warning and "priced around 5.00 GBP" in warning and "probably wrong" in warning
    assert warning in preview["effect"]["warnings"]

    # A holdings file gives tickers: EXRB against VUSA's symbol is flagged without any prices.
    holdings = await upload(client, account["id"], PORTFOLIO)
    flagged = {m["key"]: m["warning"] for m in holdings["mapped"]}
    assert "probably wrong" in flagged["Vanguard S&P 500 UCITS ETF GBP"]  # prices still differ
    assert flagged["Example Robotics ETF USD Acc GBP"] == (
        "'Example Robotics ETF USD Acc GBP' has the ticker LSE:EXRB, but it's mapped to "
        "Vanguard S&P 500 UCITS ETF (USD) Dist (VUSA.L). Change the mapping."
    )

    # Fix the wrong one with a new instrument: the remembered mapping is replaced.
    preview = await post_ok(
        client,
        f"/api/imports/{batch}/instruments",
        {"keys": ["Example Robotics ETF USD Acc GBP"]},
        status=200,
    )
    instruments = {i["name"]: i["id"] for i in (await client.get("/api/instruments")).json()}
    mapped = {m["key"]: m for m in preview["mapped"]}
    robotics = mapped["Example Robotics ETF USD Acc GBP"]
    assert robotics["instrument_id"] == instruments["Example Robotics ETF USD Acc GBP"]
    assert all(m["warning"] is None for m in mapped.values())

    # Or point it at an existing instrument ("Change").
    other = await make_instrument(client, name="Example Robotics ETF", currency="GBP")
    preview = await post_ok(
        client, url, {"key": "Example Robotics ETF USD Acc GBP", "instrument_id": other["id"]}, 200
    )
    mapped = {m["key"]: m for m in preview["mapped"]}
    assert mapped["Example Robotics ETF USD Acc GBP"]["instrument_id"] == other["id"]


async def test_set_cash_balance_starts_and_reconciles_tracking(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client)
    instrument = await make_instrument(client)
    a = account["id"]
    for body in (
        {"type": "buy", "trade_date": "2025-01-02", "quantity": "10", "amount": "-1000"},
        {"type": "sell", "trade_date": "2025-02-03", "quantity": "-5", "amount": "600"},
    ):
        await post_ok(
            client, f"/api/accounts/{a}/transactions", {**body, "instrument_id": instrument["id"]}
        )

    url = f"/api/accounts/{a}/cash-balance"
    # Tracking starts on the sale day, so its proceeds count: 600 known, 650 actual.
    result = await post_ok(client, url, {"balance_date": "2025-02-03", "balance": "650"}, 200)
    assert result["previous"] == "600"
    assert result["adjustment"]["type"] == "cash_adjustment"
    assert result["adjustment"]["amount"] == "50"
    holdings = (await client.get(f"/api/accounts/{a}/holdings")).json()
    assert holdings["cash_tracked_from"] == "2025-02-03"
    assert [(c["currency"], c["amount"]) for c in holdings["cash"]] == [("GBP", "650")]

    # Matching balance: nothing to add. Zero balance on an untracked account still starts it.
    same = await post_ok(client, url, {"balance_date": "2025-02-04", "balance": "650"}, 200)
    assert same["adjustment"] is None
    other = await make_account(client, name="Other")
    zero = await post_ok(
        client,
        f"/api/accounts/{other['id']}/cash-balance",
        {"balance_date": "2025-01-01", "balance": "0"},
        200,
    )
    assert zero["adjustment"]["amount"] == "0"


async def test_suggestions_and_catalogue_mappings_stay_in_the_household(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    mine = await make_instrument(client, name="Example Robotics ETF USD Acc", currency="GBP")

    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        theirs = await make_account(intruder, name="Theirs")
        preview: dict[str, Any] = await upload(intruder, theirs["id"], EXPORT)
        suggested = {s["instrument_id"] for u in preview["unmapped"] for s in u["suggestions"]}
        assert mine["id"] not in suggested
        await post_ok(
            intruder,
            f"/api/imports/{preview['batch']['id']}/mappings",
            {"key": "Vanguard S&P 500 UCITS ETF GBP", "catalogue_ticker": "VUSA"},
            status=200,
        )
        assert [i["name"] for i in (await intruder.get("/api/instruments")).json()] == [
            "Vanguard S&P 500 UCITS ETF (USD) Dist"
        ]

    assert [i["id"] for i in (await client.get("/api/instruments")).json()] == [mine["id"]]
