"""Interactive Brokers Flex Query (XML) imports. Fictional data."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.portfolio.brokers import ibkr
from fireplan.portfolio.importing import ImportFileError
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, create_foreign_household, make_client
from .portfolio_helpers import make_account, post_ok
from .test_imports import statuses

VUSA_ISIN = "IE00B3XXRP09"
VUSA_ATTRS = f'assetCategory="STK" symbol="VUSA" isin="{VUSA_ISIN}" listingExchange="LSEETF"'
VUSA_NAME = 'description="VANGUARD S&amp;P 500 UCITS ETF"'


def statement(account: str = "U9990001", body: str | None = None) -> str:
    return f"""
<FlexStatement accountId="{account}" fromDate="20250101" toDate="20251231" period="LastYear"
    whenGenerated="20260102;101500">
  <AccountInformation accountId="{account}" currency="GBP" name="A Example" />
  <CashReport>
    <CashReportCurrency accountId="{account}" currency="BASE_SUMMARY" endingCash="585.27" />
    <CashReportCurrency accountId="{account}" currency="GBP" startingCash="0"
        endingCash="585.246" />
    <CashReportCurrency accountId="{account}" currency="USD" endingCash="0.02356" />
  </CashReport>
  <OpenPositions>
    <OpenPosition accountId="{account}" {VUSA_ATTRS} currency="GBP" position="12"
        levelOfDetail="SUMMARY" />
  </OpenPositions>
  {body if body is not None else BODY}
</FlexStatement>"""


BODY = f"""
  <Trades>
    <Trade accountId="U9990001" {VUSA_ATTRS} currency="GBP" tradeDate="20250110"
        dateTime="20250110;093000" buySell="BUY" quantity="10" tradePrice="80" proceeds="-800"
        ibCommission="-3" ibCommissionCurrency="GBP" taxes="0" netCash="-803"
        transactionID="1001" notes="" />
    <Trade accountId="U9990001" {VUSA_ATTRS} currency="GBP" tradeDate="20250601"
        buySell="SELL" quantity="-4" tradePrice="85" proceeds="340" ibCommission="-3"
        ibCommissionCurrency="GBP" netCash="337" transactionID="1002" />
    <Trade accountId="U9990001" assetCategory="CASH" symbol="GBP.USD" description="GBP.USD"
        currency="USD" tradeDate="20250701" buySell="BUY" quantity="100" tradePrice="1.254764"
        proceeds="-125.4764395" ibCommission="0" ibCommissionCurrency="USD" netCash="0"
        transactionID="1003" notes="AFx" />
    <Trade accountId="U9990001" {VUSA_ATTRS} currency="GBP" tradeDate="20250115"
        buySell="BUY (Ca.)" quantity="1" proceeds="-80" netCash="-80" transactionID="1004" />
    <Trade accountId="U9990001" assetCategory="OPT" symbol="XYZ 250620C00010000"
        currency="USD" tradeDate="20250120" buySell="BUY" quantity="1" netCash="-12"
        transactionID="1005" />
  </Trades>
  <CorporateActions>
    <CorporateAction accountId="U9990001" {VUSA_ATTRS} currency="GBP" type="FS"
        dateTime="20251015;202500" quantity="6" amount="0" actionID="A1"
        transactionID="3001" />
    <CorporateAction accountId="U9990001" {VUSA_ATTRS} currency="GBP" type="TC"
        dateTime="20251020;202500" quantity="1" transactionID="3002" />
  </CorporateActions>
  <CashTransactions>
    <CashTransaction accountId="U9990001" type="Deposits/Withdrawals" currency="GBP"
        dateTime="20250105" amount="1000" transactionID="2001"
        description="CASH RECEIPTS / ELECTRONIC FUND TRANSFERS" levelOfDetail="DETAIL" />
    <CashTransaction accountId="U9990001" type="Deposits/Withdrawals" currency="GBP"
        dateTime="20251201" amount="-50" transactionID="2002"
        description="DISBURSEMENT INITIATED BY A EXAMPLE" levelOfDetail="DETAIL" />
    <CashTransaction accountId="U9990001" type="Broker Interest Received" currency="GBP"
        dateTime="20250805" amount="1.25" transactionID="2003"
        description="GBP CREDIT INT FOR JUL-2025" />
    <CashTransaction accountId="U9990001" {VUSA_ATTRS} type="Dividends" currency="USD"
        dateTime="20250625" amount="130" transactionID="2004"
        description="VUSA CASH DIVIDEND USD 0.30 PER SHARE" />
    <CashTransaction accountId="U9990001" {VUSA_ATTRS} type="Withholding Tax" currency="USD"
        dateTime="20250625" amount="-4.5" transactionID="2009"
        description="VUSA CASH DIVIDEND - US TAX" />
    <CashTransaction accountId="U9990001" type="Other Fees" currency="GBP"
        dateTime="20250403;202000" amount="-0.02" transactionID="2005"
        description="EXAMPLE DATA FEE FOR APR 2025" />
    <CashTransaction accountId="U9990001" type="Other Fees" currency="GBP"
        dateTime="20250403;202000" amount="0.02" transactionID="2006"
        description="EXAMPLE DATA FEE FOR APR 2025" />
    <CashTransaction accountId="U9990001" type="Other Fees" currency="GBP"
        dateTime="20250910" amount="1" transactionID="2007" description="FEE REFUND" />
    <CashTransaction accountId="U9990001" type="Price Adjustments" currency="GBP"
        dateTime="20250911" amount="1" transactionID="2008" description="ADJUSTMENT" />
  </CashTransactions>
  <Transfers />
"""


def flex(*statements: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<FlexQueryResponse queryName="fireplan" type="AF">\n'
        f'<FlexStatements count="{len(statements)}">'
        + "".join(statements)
        + "</FlexStatements></FlexQueryResponse>\n"
    ).encode()


EXPORT = flex(statement())


def by_external_id(rows: list[Any]) -> dict[str, Any]:
    return {r.data["external_id"]: r for r in rows if r.data.get("external_id")}


def test_parses_trades_conversions_cash_and_corporate_actions() -> None:
    assert ibkr.is_flex_xml(EXPORT)
    assert not ibkr.is_flex_xml(b"Date,Type,Amount\n")
    [st] = ibkr.parse(EXPORT)
    assert (st.account_id, str(st.from_date), str(st.to_date), st.base_currency) == (
        "U9990001",
        "2025-01-01",
        "2025-12-31",
        "GBP",
    )
    # Statement figures for the preview's reconciliation.
    assert st.cash == {"GBP": "585.246", "USD": "0.02356"}
    [pos] = st.positions
    assert (pos.isin, pos.ticker, pos.exchange, pos.quantity) == (VUSA_ISIN, "VUSA", "LSE", "12")

    rows = by_external_id(st.rows)
    buy = rows["1001"].data
    assert (buy["type"], buy["quantity"], buy["amount"], buy["price"]) == (
        "buy",
        "10",
        "-803",
        "80",
    )
    assert (buy["ticker"], buy["exchange"], buy["isin"], buy["trade_date"]) == (
        "VUSA",
        "LSE",
        VUSA_ISIN,
        "2025-01-10",
    )
    sale = rows["1002"].data
    assert (sale["type"], sale["quantity"], sale["amount"]) == ("sell", "-4", "337")

    # A currency trade is two linked fx legs; the 7th decimal place is rounded.
    gbp, usd = rows["1003:GBP"].data, rows["1003:USD"].data
    assert (gbp["type"], gbp["amount"], usd["type"], usd["amount"]) == (
        "fx",
        "100",
        "fx",
        "-125.47644",
    )
    assert gbp["link"] == usd["link"] == "1003"
    assert gbp["description"] == "Automatic currency conversion GBP.USD"

    assert rows["1004"].ignored == "Cancelled trade; skipped"
    assert rows["1005"].error == "IBKR asset category OPT isn't supported yet"

    kinds = {k: (r.data.get("type"), r.data.get("amount")) for k, r in rows.items()}
    assert kinds["2001"] == ("deposit", "1000")
    assert kinds["2002"] == ("withdrawal", "-50")
    assert kinds["2003"] == ("interest", "1.25")
    assert kinds["2004"] == ("dividend", "130")
    assert rows["2004"].data["isin"] == VUSA_ISIN
    assert kinds["2009"] == ("fee", "-4.5")  # withholding tax, on the instrument
    assert rows["2009"].data["isin"] == VUSA_ISIN
    # A fee and its reversal on the same day are skipped; a lone positive fee is an error.
    assert rows["2005"].ignored == rows["2006"].ignored == ibkr.REVERSED_FEE
    assert rows["2007"].error == "a positive fee (a refund?) isn't supported yet"
    assert (
        rows["2008"].error == "IBKR cash transaction type 'Price Adjustments' isn't supported yet"
    )

    split = rows["3001"].data
    assert (split["type"], split["quantity"], split["amount"]) == ("split", "6", "0")
    assert rows["3002"].error == "IBKR corporate action 'TC' isn't supported yet"

    # Rows are numbered in date order.
    assert [r.row_number for r in st.rows] == list(range(1, len(st.rows) + 1))
    dates: list[str] = [r.data["trade_date"] for r in st.rows if r.data.get("trade_date")]
    assert dates == sorted(dates)
    # The account ID isn't copied into the rows.
    assert all("accountId" not in r.data["raw"] for r in st.rows)


def test_rejects_files_that_are_not_flex_statements() -> None:
    with pytest.raises(ImportFileError, match="DTD"):
        ibkr.parse(
            b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]>'
            b"<FlexQueryResponse>&a;</FlexQueryResponse>"
        )
    with pytest.raises(ImportFileError, match="can't be read"):
        ibkr.parse(b"<FlexQueryResponse><FlexStatements>")
    with pytest.raises(ImportFileError, match="isn't an IBKR"):
        ibkr.parse(b"<Other/>")
    with pytest.raises(ImportFileError, match="no statements"):
        ibkr.parse(b'<FlexQueryResponse><FlexStatements count="0"/></FlexQueryResponse>')


def test_a_split_that_changes_the_isin_is_an_error() -> None:
    body = f"""<CorporateActions>
      <CorporateAction {VUSA_ATTRS} currency="GBP" type="FS" dateTime="20251015" quantity="-6"
          actionID="A2" transactionID="1" />
      <CorporateAction assetCategory="STK" symbol="VUSA" isin="IE0000000001" currency="GBP"
          type="FS" dateTime="20251015" quantity="12" actionID="A2" transactionID="2" />
    </CorporateActions>"""
    [st] = ibkr.parse(flex(statement(body=body)))
    assert {r.error for r in st.rows} == {"this split changes the ISIN, which isn't supported yet"}


async def upload_xml(client: AsyncClient, account_id: str, content: bytes, code: int = 201) -> Any:
    response = await client.post(
        "/api/imports",
        data={"account_id": account_id},
        files={"file": ("statement.xml", content, "application/xml")},
    )
    assert response.status_code == code, response.text
    return response.json()


async def test_ibkr_import_routes_links_conversions_and_reconciles(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    account = await make_account(client, name="IBKR GIA", wrapper="gia")
    a = account["id"]
    preview = await upload_xml(client, a, EXPORT)
    batch = preview["batch"]["id"]
    assert preview["batch"]["source"] == "ibkr"
    assert [u["key"] for u in preview["unmapped"]] == [VUSA_ISIN]
    # The account takes the statement's IBKR ID.
    assert (await client.get(f"/api/accounts/{a}")).json()["broker_account_id"] == "U9990001"
    # The preview shows no internal link keys.
    assert all("link" not in r["data"] for r in preview["rows"])
    warnings = preview["effect"]["warnings"]
    assert any("IBKR reports 12 units of VUSA" in w and "isn't matched" in w for w in warnings)

    preview = await post_ok(
        client,
        f"/api/imports/{batch}/mappings",
        {"key": VUSA_ISIN, "catalogue_ticker": "VUSA"},
        200,
    )
    # Positions match and cash is within a penny of IBKR's (its sales tax isn't a row).
    assert not any("IBKR" in w for w in preview["effect"]["warnings"]), preview["effect"]
    committed = await post_ok(client, f"/api/imports/{batch}/commit", {"skip_invalid": True}, 200)
    # Trades, both fx legs, cash rows and the split; not the ignored or error rows.
    assert committed["created"] == 10

    txs = (await client.get(f"/api/accounts/{a}/transactions")).json()["items"]
    legs = [t for t in txs if t["type"] == "fx"]
    assert sorted((t["currency"], t["amount"]) for t in legs) == [
        ("GBP", "100"),
        ("USD", "-125.47644"),
    ]
    assert legs[0]["link_id"] is not None and legs[0]["link_id"] == legs[1]["link_id"]
    holdings = (
        await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2025-12-31"})
    ).json()
    assert [Decimal(h["quantity"]) for h in holdings["holdings"]] == [12]
    assert sorted((c["currency"], Decimal(c["amount"])) for c in holdings["cash"]) == [
        ("GBP", Decimal("585.25")),
        ("USD", Decimal("0.02356")),
    ]

    # Re-importing dedupes on IBKR's transaction IDs.
    again = await upload_xml(client, a, EXPORT)
    assert set(statuses(again)) == {"duplicate", "ignored", "error"}

    # Changed figures in a later statement are reported.
    later = EXPORT.replace(b'position="12"', b'position="13"')
    preview = await upload_xml(client, a, later)
    assert any(
        "IBKR reports 13 units of" in w and "the ledger would have 12" in w
        for w in preview["effect"]["warnings"]
    )


async def test_one_conversion_leg_is_never_imported_alone(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    preview = await upload_xml(client, a, EXPORT)
    await post_ok(
        client, f"/api/imports/{preview['batch']['id']}/commit", {"skip_invalid": True}, 200
    )

    # A pair where one leg is already imported: the other is an error, not imported alone.
    half = EXPORT.replace(b'symbol="GBP.USD"', b'symbol="GBP.EUR"').replace(
        b'currency="USD" tradeDate="20250701"', b'currency="EUR" tradeDate="20250701"'
    )
    preview = await upload_xml(client, a, half)
    fx_rows = {r["data"]["currency"]: r for r in preview["rows"] if r["data"].get("type") == "fx"}
    assert fx_rows["GBP"]["status"] == "duplicate"
    assert (fx_rows["EUR"]["status"], fx_rows["EUR"]["message"]) == (
        "error",
        "The other side of this currency conversion can't be imported",
    )


async def test_statements_are_routed_by_the_ibkr_account_id(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    first = await make_account(client, name="IBKR one", wrapper="gia")
    second = await make_account(client, name="IBKR two", wrapper="gia")
    await upload_xml(client, first["id"], EXPORT)

    # The ID belongs to the first account.
    error = await upload_xml(client, second["id"], EXPORT, 422)
    assert error["detail"] == "This statement is for IBKR account U9990001, which is 'IBKR one'."

    # Two statements: an account without an ID can't tell which is its own.
    both = flex(statement(), statement("U9990002", body=""))
    error = await upload_xml(client, second["id"], both, 422)
    assert "several IBKR accounts (U9990001, U9990002)" in error["detail"]

    # With its ID set, it takes its own statement and mentions the other.
    patched = await client.patch(
        f"/api/accounts/{second['id']}", json={"broker_account_id": " u9990002 "}
    )
    assert patched.json()["broker_account_id"] == "U9990002", patched.text
    preview = await upload_xml(client, second["id"], both)
    assert preview["rows"] == []
    assert any(
        "also has statements for IBKR account U9990001" in w for w in preview["effect"]["warnings"]
    )

    # A file without this account's statement.
    error = await upload_xml(client, second["id"], EXPORT, 422)
    assert error["detail"] == (
        "This file has no statement for this account's IBKR ID U9990002 (it has U9990001)."
    )


async def test_broker_account_ids_are_unique_per_household(
    app: FastAPI,
    client: AsyncClient,
    login_as: LoginAs,
    db: async_sessionmaker[AsyncSession],
) -> None:
    await login_as(client)
    mine = await make_account(client, name="Mine", wrapper="gia", broker_account_id="U9990001")
    assert mine["broker_account_id"] == "U9990001"
    response = await client.post(
        "/api/accounts", json={"name": "Dup", "wrapper": "gia", "broker_account_id": "U9990001"}
    )
    assert response.status_code == 409
    other = await make_account(client, name="Other", wrapper="gia")
    response = await client.patch(
        f"/api/accounts/{other['id']}", json={"broker_account_id": "U9990001"}
    )
    assert response.status_code == 409
    response = await client.patch(f"/api/accounts/{other['id']}", json={"broker_account_id": "U 1"})
    assert response.status_code == 422
    # Setting its own ID again is fine; null clears it.
    response = await client.patch(
        f"/api/accounts/{mine['id']}", json={"broker_account_id": "U9990001"}
    )
    assert response.status_code == 200
    response = await client.patch(f"/api/accounts/{mine['id']}", json={"broker_account_id": None})
    assert response.json()["broker_account_id"] is None
    await client.patch(f"/api/accounts/{mine['id']}", json={"broker_account_id": "U9990001"})

    # Another household may use the same ID, and its uploads never see my accounts.
    _, _, token = await create_foreign_household(db)
    async with make_client(app) as intruder:
        intruder.cookies.set(SESSION_COOKIE, token)
        theirs = await make_account(intruder, name="Theirs", wrapper="gia")
        preview = await upload_xml(intruder, theirs["id"], EXPORT)
        assert preview["batch"]["source"] == "ibkr"
        got = (await intruder.get(f"/api/accounts/{theirs['id']}")).json()
        assert got["broker_account_id"] == "U9990001"
        await upload_xml(intruder, mine["id"], EXPORT, 404)
    assert (await client.get(f"/api/accounts/{mine['id']}")).json()["broker_account_id"] == (
        "U9990001"
    )
