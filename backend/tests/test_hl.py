"""Hargreaves Lansdown transaction-history and holdings imports. Fictional data."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fireplan.portfolio import brokers
from fireplan.portfolio.brokers import hl, hl_portfolio
from fireplan.portfolio.importing import ImportFileError, ImportSource
from httpx import AsyncClient

from .conftest import LoginAs
from .portfolio_helpers import make_account, post_ok
from .test_imports import statuses, upload

VUSA = "Vanguard Funds Plc S&P 500 UCITS ETF USD(GBP)"
FUND = "Example Managed Class B - Accumulation (GBP)"
TRUST = "Example Trust plc Ordinary Shares 5p"

# Same layout as the real export: Windows-1252, preamble lines, newest first, signed values,
# prices in pence, "n/a" for cash rows, repeated references on fee/interest/transfer rows.
EXPORT = (
    "Portfolio Summary\n"
    "Client Name:,Mr A Example\n"
    "Client Number:,1234567\n"
    "Valuation as at,20-12-2026 18:00\n"
    "\n"
    "Trade date,Settle date,Reference,Description,Unit cost (p),Quantity,Value (£)\n"
    '"10/12/2026","10/12/2026","DRIBEX0001","Income Re-Investment Example Trust","n/a","n/a",'
    '"18.04"\n'
    f'"10/12/2026","12/12/2026","B100000004","{TRUST} 1 @  1520.000000","1520.000000",'
    '"1.000000","-15.28"\n'
    '"09/12/2026","09/12/2026","INTEREST","Interest From 10/11/2026 TO 09/12/2026","n/a","n/a",'
    '"0.08"\n'
    '"08/12/2026","08/12/2026","MANAGE FEE","HL SIPP To A/C 01X0000000000","n/a","n/a","-23.67"\n'
    f'"23/11/2026","26/11/2026","B100000003","{FUND} .651 @  1661.000000","1661.000000",'
    '"0.651000","-10.81"\n'
    '"21/11/2026","21/11/2026","URIB123456","Unit Rebate Re-Investment Example Managed Class B '
    '(Ac","n/a","n/a","10.44"\n'
    f'"02/01/2025","07/01/2025","S100000001","{FUND} Fee Sale - 9.837 @  1514.994408",'
    '"1514.994408","9.837000","149.03"\n'
    '"28/11/2024","01/12/2024","Card Web","Sipp Contribution ","n/a","n/a","1000.00"\n'
    '"14/07/2020","14/07/2020","DRIBEX0002","Income Re-Investment Vanguard Funds plc","n/a",'
    '"n/a","187.43"\n'
    '"01/06/2020","01/06/2020","XYZ","Something Odd","n/a","n/a","5.00"\n'
    f'"22/05/2020","28/05/2020","B100000002","{FUND} 100 @  1244.000000","1244.000000",'
    '"100.000000","-1244.00"\n'
    '"05/05/2020","05/05/2020","BACS","Sipp Transfer (BACS) ","n/a","n/a","1250.00"\n'
    f'"14/04/2020","16/04/2020","B100000001","{VUSA} 1533 @  4263.8374","4263.8374",'
    '"1,533.000000","-65376.58"\n'
    '"08/04/2020","08/04/2020","BACS","Sipp Transfer (BACS) ","n/a","n/a","45297.79"\n'
    '"08/04/2020","08/04/2020","BACS","Sipp Transfer (BACS) ","n/a","n/a","20121.12"\n'
).encode("cp1252")

HOLDINGS = (
    "HL SIPP, , , ,\n"
    "Client Name:,Mr A Example, , ,\n"
    "Client Number:, 1234567, , ,\n"
    "Spreadsheet created at,20-12-2026 18:00, , ,\n"
    "\n"
    'Stock value:,"150,000.00", , ,\n'
    'Total cash:,"1,400.00", , ,\n'
    'Amount available to invest:,"1,395.30", , ,\n'
    'Total value:,"151,400.00", , ,\n'
    "\n"
    "Code,Stock,Units held,Price (pence),Value (£),Cost (£),Gain/loss (£),Gain/loss (%),\n"
    f'"B123456","{FUND}","90.814","1,745.00","1,584.70","1,200.00","384.70","32.06"\n'
    f'"EXT","{TRUST}","1","1,593.00","15.93","15.28","0.65","4.25"\n'
    f'"VUSA","{VUSA}","1,600","5,000.00","80,000.00","68,000.00","12,000.00","17.65"\n'
    '"","Totals","","","81,600.63","69,215.28","12,385.35","17.89"\n'
    "\n"
    '"Shares are valued at the bid-price, delayed by 15 minutes."\n'
).encode("cp1252")


def test_finds_the_header_after_the_preamble_and_parses_the_export() -> None:
    table = brokers.read_table(EXPORT)
    assert table.source is ImportSource.HL
    assert table.preamble[0] == ["Portfolio Summary"]
    assert table.headers[-1] == "Value (£)"
    rows = hl.parse(table.headers, table.rows, table.preamble)
    by_ref = {r.data["raw"]["Reference"]: r for r in rows}
    assert all(r.ignored is None for r in rows)

    buy = by_ref["B100000001"].data
    assert (buy["type"], buy["name"], buy["quantity"], buy["amount"]) == (
        "buy",
        VUSA,
        "1533",
        "-65376.58",
    )
    assert (buy["price"], buy["price_currency"], buy["external_id"], buy["trade_date"]) == (
        "4263.8374",
        "GBX",
        "B100000001",
        "2020-04-14",
    )
    sale = by_ref["S100000001"].data
    assert (sale["type"], sale["name"], sale["quantity"], sale["amount"]) == (
        "sell",
        FUND,
        "-9.837",
        "149.03",
    )
    assert by_ref["B100000003"].data["quantity"] == "0.651"

    # Dividends and loyalty bonuses: linked to the full names traded in the file.
    assert (by_ref["DRIBEX0001"].data["type"], by_ref["DRIBEX0001"].data["name"]) == (
        "dividend",
        TRUST,
    )
    assert by_ref["DRIBEX0002"].data["name"] == VUSA
    rebate = by_ref["URIB123456"].data
    assert (rebate["type"], rebate["name"], rebate["amount"]) == ("dividend", FUND, "10.44")
    assert rebate["external_id"] is None

    kinds = {r.data["raw"]["Reference"]: r.data.get("type") for r in rows}
    assert (kinds["INTEREST"], kinds["MANAGE FEE"], kinds["Card Web"], kinds["BACS"]) == (
        "interest",
        "fee",
        "deposit",
        "transfer_in",
    )
    fee = by_ref["MANAGE FEE"].data
    assert (fee["amount"], fee["name"], fee["external_id"]) == ("-23.67", None, None)
    assert by_ref["XYZ"].error == "unknown HL transaction 'Something Odd'"


def test_dividend_payers_link_only_to_a_single_matching_name() -> None:
    names = [VUSA, FUND, "Vanguard Funds Plc FTSE 100 UCITS ETF (GBP)"]
    assert hl.link_payer("Example Managed (Acc)", names) == FUND
    assert hl.link_payer("Example Managed Class B (Ac", names) == FUND
    assert hl.link_payer("Vanguard Funds plc", names) is None  # two Vanguard lines
    assert hl.link_payer("Vanguard Funds plc", names[:2]) == VUSA
    assert hl.link_payer("Another Trust", names) is None

    # Without the trade in the same file, the short name is kept for mapping.
    lines = EXPORT.decode("cp1252").splitlines()
    only_dividend = "\n".join([*lines[:6], lines[6]]).encode("cp1252")
    table = brokers.read_table(only_dividend)
    [row] = hl.parse(table.headers, table.rows, table.preamble)
    assert (row.data["type"], row.data["name"]) == ("dividend", "Example Trust")


def test_parses_the_holdings_export() -> None:
    table = brokers.read_table(HOLDINGS)
    assert table.source is ImportSource.HL_PORTFOLIO
    rows = hl_portfolio.parse(table.headers, table.rows, table.preamble)
    fund, trust, vusa, totals, note, cash = rows
    assert (fund.data["snapshot"], fund.data["name"], fund.data["sedol"]) == (
        "holding",
        FUND,
        "B123456",
    )
    assert fund.data["ticker"] is None and fund.data["exchange"] is None
    assert (vusa.data["ticker"], vusa.data["exchange"], vusa.data["quantity"]) == (
        "VUSA",
        "LSE",
        "1600",
    )
    assert (vusa.data["price"], vusa.data["price_currency"], vusa.data["book_cost"]) == (
        "5000",
        "GBX",
        "68000",
    )
    assert trust.data["trade_date"] == "2026-12-20"
    assert totals.ignored == "Totals line" and note.ignored == "Not a holding (a note)"
    assert (cash.data["snapshot"], cash.data["amount"], cash.data["currency"]) == (
        "cash",
        "1400",
        "GBP",
    )
    assert hl_portfolio.is_sedol("0601016") and not hl_portfolio.is_sedol("0601017")
    assert not hl_portfolio.is_sedol("VUSA")

    # No date in the preamble: every row is an error rather than guessing one.
    undated = HOLDINGS.replace(b"Spreadsheet created at,20-12-2026 18:00, , ,\n", b"")
    table = brokers.read_table(undated)
    parsed = hl_portfolio.parse(table.headers, table.rows, table.preamble)
    assert parsed[0].error and "no date" in parsed[0].error


def test_files_without_a_known_header_fall_back_to_the_first_row() -> None:
    table = brokers.read_table(b"Date,Type,Amount\n2025-01-02,Deposit,100\n")
    assert (table.source, table.headers, table.preamble) == (
        ImportSource.GENERIC_CSV,
        ["Date", "Type", "Amount"],
        [],
    )
    with pytest.raises(ImportFileError):
        brokers.read_table(b"Portfolio Summary\n")


async def test_hl_import_tracks_cash_and_reconciles_to_the_holdings_file(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client, name="HL SIPP", wrapper="sipp")
    a = account["id"]
    preview = await upload(client, a, EXPORT)
    batch = preview["batch"]["id"]
    assert preview["batch"]["source"] == "hl"
    assert {u["key"] for u in preview["unmapped"]} == {VUSA, FUND, TRUST}
    assert preview["batch"]["counts"]["error"] == 1

    # A transactions file isn't a holdings file.
    response = await client.put(f"/api/imports/{batch}/options", json={"source": "hl_portfolio"})
    assert response.status_code == 422
    response = await client.put(f"/api/imports/{batch}/options", json={"source": "hl"})
    assert response.status_code == 200, response.text

    await post_ok(
        client, f"/api/imports/{batch}/mappings", {"key": VUSA, "catalogue_ticker": "VUSA"}, 200
    )
    preview = await post_ok(
        client, f"/api/imports/{batch}/instruments", {"keys": [FUND, TRUST]}, status=200
    )
    assert preview["unmapped"] == []
    committed = await post_ok(client, f"/api/imports/{batch}/commit", {"skip_invalid": True}, 200)
    assert committed["created"] == 14  # all but the unknown row

    # The export has every cash movement, so cash is tracked from the first transfer in.
    holdings = (
        await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2026-12-19"})
    ).json()
    assert holdings["cash_tracked_from"] == "2020-04-08"
    assert [(c["currency"], c["amount"]) for c in holdings["cash"]] == [("GBP", "1363.59")]
    instruments = {i["name"]: i for i in (await client.get("/api/instruments")).json()}
    fund_id = instruments[FUND]["id"]
    units = {h["instrument_id"]: h["quantity"] for h in holdings["holdings"]}
    assert units[fund_id] == "90.814"

    txs = (await client.get(f"/api/accounts/{a}/transactions")).json()["items"]
    by_ext = {t["external_id"]: t for t in txs if t["external_id"]}
    assert by_ext["B100000001"]["price"] == "42.638374"  # pence -> VUSA's GBP line
    assert by_ext["S100000001"]["price"] == "1514.994408"  # a GBX line created from the file
    rebate = next(t for t in txs if t["type"] == "dividend" and t["amount"] == "10.44")
    assert rebate["instrument_id"] == fund_id

    # Re-importing: trades dedupe on HL's reference, the other rows on their content.
    again = await upload(client, a, EXPORT)
    assert set(statuses(again)) == {"duplicate", "error"}

    # Holdings: the fund and trust match, VUSA is 67 units short, and the cash differs.
    preview = await upload(client, a, HOLDINGS)
    batch = preview["batch"]["id"]
    assert preview["batch"]["source"] == "hl_portfolio"
    assert statuses(preview) == ["duplicate", "duplicate", "new", "ignored", "ignored", "new"]
    assert preview["rows"][2]["message"] == (
        "fireplan has 1533 units on 20 Dec 2026: adds 67 (opening position)"
    )
    assert preview["rows"][5]["message"] == "Sets GBP cash to 1400 (fireplan: 1363.59)"
    await post_ok(client, f"/api/imports/{batch}/commit", {}, status=200)
    holdings = (
        await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2026-12-20"})
    ).json()
    assert [(c["currency"], Decimal(c["amount"])) for c in holdings["cash"]] == [
        ("GBP", Decimal(1400))
    ]
    again = await upload(client, a, HOLDINGS)
    assert statuses(again) == [
        "duplicate",
        "duplicate",
        "duplicate",
        "ignored",
        "ignored",
        "duplicate",
    ]
