"""Interactive Brokers Flex Query (XML) imports. Fictional data."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fireplan.auth.deps import SESSION_COOKIE
from fireplan.portfolio.brokers import ibkr
from fireplan.portfolio.importing import ImportFileError, InstrumentIndex
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .conftest import LoginAs, create_foreign_household, make_client
from .portfolio_helpers import add_tx, make_account, make_instrument, post_ok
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
        endingCash="584.996" />
    <CashReportCurrency accountId="{account}" currency="USD" endingCash="0.02356" />
  </CashReport>
  <OpenPositions>
    <OpenPosition accountId="{account}" {VUSA_ATTRS} currency="GBP" position="12"
        levelOfDetail="SUMMARY" />
  </OpenPositions>
  {body if body is not None else BODY}
  <SecuritiesInfo>
    <SecurityInfo {VUSA_ATTRS} conid="9990101" currency="GBP" {VUSA_NAME} />
  </SecuritiesInfo>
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
    <CashTransaction accountId="U9990001" type="Withholding Tax" currency="GBP"
        dateTime="20250805" amount="-0.25" transactionID="2010"
        description="WITHHOLDING @ 20% ON CREDIT INT FOR JUL-2025" />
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
    assert st.cash == {"GBP": "584.996", "USD": "0.02356"}
    assert st.positions is not None
    [pos] = st.positions
    assert (pos.isin, pos.ticker, pos.exchange, pos.quantity) == (VUSA_ISIN, "VUSA", "LSE", "12")
    # Mapping keys are exchange-qualified, so equal tickers elsewhere don't share a mapping.
    assert pos.symbol == "LSE:VUSA"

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
    assert buy["execution_order"] == 34200  # 09:30:00
    sale = rows["1002"].data
    assert (sale["type"], sale["quantity"], sale["amount"]) == ("sell", "-4", "337")
    assert "execution_order" not in sale  # no dateTime with time part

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
    dividend = rows["2004"].data
    # The security's own name and currency (SecuritiesInfo), not the payment's.
    assert (dividend["isin"], dividend["name"], dividend["price_currency"]) == (
        VUSA_ISIN,
        "VANGUARD S&P 500 UCITS ETF",
        "GBP",
    )
    assert dividend["description"] == "VUSA CASH DIVIDEND USD 0.30 PER SHARE"
    assert kinds["2009"] == ("fee", "-4.5")  # withholding tax, on the instrument
    assert rows["2009"].data["isin"] == VUSA_ISIN
    # Tax on credit interest has no security: an account-level fee.
    assert kinds["2010"] == ("fee", "-0.25")
    assert "isin" not in rows["2010"].data and "symbol" not in rows["2010"].data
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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("20250601;143000", 52200),
        ("20250601;000000", 0),
        ("20250601;235959", 86399),
        ("2025-06-01 14:30:00", 52200),
        ("20250601", None),
        (None, None),
        ("", None),
        ("20250601;", None),
        ("20250601;25", None),
        ("20250601;256199", None),
    ],
)
def test_time_seconds(text: str | None, expected: int | None) -> None:
    assert ibkr._time_seconds(text) == expected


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


def test_splits_in_several_rows_or_with_cash_are_errors() -> None:
    body = f"""<CorporateActions>
      <CorporateAction {VUSA_ATTRS} currency="GBP" type="FS" dateTime="20251015" quantity="-6"
          actionID="A2" transactionID="1" />
      <CorporateAction {VUSA_ATTRS} currency="GBP" type="FS" dateTime="20251015" quantity="12"
          actionID="A2" transactionID="2" />
      <CorporateAction {VUSA_ATTRS} currency="GBP" type="RS" dateTime="20251101" quantity="-3"
          amount="5" actionID="A3" transactionID="3" />
    </CorporateActions>"""
    [st] = ibkr.parse(flex(statement(body=body)))
    errors = {r.data["external_id"]: r.error for r in st.rows}
    several = "a split in several rows (units removed and reissued) isn't supported yet"
    assert errors == {
        "1": several,
        "2": several,
        "3": "a split with a cash amount isn't supported yet",
    }


def trade(**attrs: str) -> str:
    fields = {
        "currency": "GBP",
        "tradeDate": "20250110",
        "buySell": "BUY",
        "quantity": "10",
        "tradePrice": "80",
        "proceeds": "-800",
        "netCash": "-803",
        "transactionID": "1",
        **attrs,
    }
    cells = " ".join(f'{k}="{v}"' for k, v in fields.items() if v)
    return f"<Trades><Trade {VUSA_ATTRS} {cells} /></Trades>"


def parse_one(body: str) -> Any:
    [st] = ibkr.parse(flex(statement(body=body)))
    [row] = st.rows
    return row


def test_incomplete_or_ambiguous_rows_are_errors() -> None:
    # Month- or day-first dates are ambiguous: only the documented yyyyMMdd is accepted.
    assert parse_one(trade(tradeDate="01/10/2025")).error == ibkr.WRONG_DATE_FORMAT
    assert parse_one(trade(tradeDate="2025-01-10")).data["trade_date"] == "2025-01-10"
    # Without Net Cash or Proceeds the amount would be commission alone.
    no_cash = parse_one(trade(netCash="", proceeds=""))
    assert no_cash.error == "the trade has no Net Cash or Proceeds (add them to the query)"
    fallback = parse_one(trade(netCash="", ibCommission="-3", ibCommissionCurrency="GBP"))
    assert fallback.data["amount"] == "-803"
    # Proceeds plus a commission of unknown currency can't be added up.
    no_ccy = parse_one(trade(netCash="", ibCommission="-3"))
    assert no_ccy.error == ibkr.NO_COMMISSION_CURRENCY

    fx = (
        '<Trades><Trade assetCategory="CASH" symbol="GBP.USD" currency="USD" '
        'tradeDate="20250701" buySell="BUY" quantity="100" proceeds="-125" {} /></Trades>'
    )
    # Every importable row needs IBKR's transaction ID: it's the dedupe key across uploads.
    assert parse_one(fx.format("")).error == ibkr.NO_TRANSACTION_ID
    assert parse_one(trade(transactionID="")).error == ibkr.NO_TRANSACTION_ID
    cash = (
        '<CashTransactions><CashTransaction type="Deposits/Withdrawals" currency="GBP" '
        'dateTime="20250105" amount="1000" description="DEPOSIT" /></CashTransactions>'
    )
    assert parse_one(cash).error == ibkr.NO_TRANSACTION_ID
    split = (
        f'<CorporateActions><CorporateAction {VUSA_ATTRS} currency="GBP" type="FS" '
        'dateTime="20251015" quantity="6" transactionID="9" {} /></CorporateActions>'
    )
    # Without an Action ID, a split in several rows looks like separate splits.
    assert parse_one(split.format("")).error == "a split without an Action ID (add it to the query)"
    assert parse_one(split.format('actionID="A9"')).error is None
    # Figures beyond NUMERIC(20,6), or absurd exponents, are row errors, not crashes.
    assert parse_one(trade(quantity="100000000000000")).error == "'100000000000000' is too large"
    assert parse_one(trade(netCash="1e100")).error == "'1e100' is too large"
    # A positive commission (a credit) stays positive, so the ledger refuses it as a fee.
    [st] = ibkr.parse(
        flex(
            statement(
                body=fx.format('transactionID="7" ibCommission="2" ibCommissionCurrency="USD"')
            )
        )
    )
    commission = by_external_id(st.rows)["7:commission"].data
    assert (commission["type"], commission["amount"]) == ("fee", "2")
    # Without its currency the fee could hit either balance: an error, not a guess.
    [st] = ibkr.parse(flex(statement(body=fx.format('transactionID="7" ibCommission="-2"'))))
    assert by_external_id(st.rows)["7:commission"].error == ibkr.NO_COMMISSION_CURRENCY


def test_a_reused_ticker_mapping_loses_to_the_rows_isin() -> None:
    @dataclass
    class Inst:
        id: uuid.UUID
        isin: str | None
        currency: str = "GBP"
        yahoo: str | None = None

        def symbol_for(self, source: Any) -> str | None:
            return self.yahoo

    old, new = Inst(uuid.uuid4(), "GB0000000001"), Inst(uuid.uuid4(), VUSA_ISIN)
    bare = Inst(uuid.uuid4(), None)
    mappings = {"LSE:VUSA": old.id, "LSE:BARE": bare.id}
    index = InstrumentIndex.build(cast(Any, [old, new, bare]), mappings)
    # The ticker was remembered for another security: the row's ISIN wins.
    assert index.find({"symbol": "LSE:VUSA", "isin": VUSA_ISIN}) == new.id
    # Without an ISIN (or with the same one) the remembered mapping still applies.
    assert index.find({"symbol": "LSE:VUSA"}) == old.id
    assert index.find({"symbol": "LSE:VUSA", "isin": "GB0000000001"}) == old.id
    # A mapping to an instrument without an ISIN loses to one with the row's exact ISIN...
    assert index.find({"symbol": "LSE:BARE", "isin": VUSA_ISIN}) == new.id
    # ...but stands when no instrument has that ISIN.
    assert index.find({"symbol": "LSE:BARE", "isin": "GB0000000002"}) == bare.id

    # Two lines of one ISIN: a row naming its listing goes to that line, even if the ISIN
    # was mapped to the other (from a row without a listing).
    gbp = Inst(uuid.uuid4(), VUSA_ISIN, "GBP", "VUSA.L")
    usd = Inst(uuid.uuid4(), VUSA_ISIN, "USD", "VUSD.L")
    index = InstrumentIndex.build(cast(Any, [gbp, usd]), {VUSA_ISIN: gbp.id})
    row = {"isin": VUSA_ISIN, "listing": "LSE:VUSD", "ticker": "VUSD", "exchange": "LSE"}
    assert index.find(row) == usd.id
    index = InstrumentIndex.build(cast(Any, [gbp, usd]), {"LSE:VUSD": usd.id})
    assert index.find(row) == usd.id
    assert index.find({**row, "listing": "LSE:VUSA", "ticker": "VUSA"}) == gbp.id
    # Without a listing (AJ Bell, HL) the ISIN mapping applies as before.
    index = InstrumentIndex.build(cast(Any, [gbp, usd]), {VUSA_ISIN: gbp.id})
    assert index.find({"isin": VUSA_ISIN, "ticker": "VUSD", "exchange": "LSE"}) == gbp.id


def test_security_rows_need_more_than_a_ticker() -> None:
    bare = 'assetCategory="STK" symbol="VUSA"'
    # A trade, a dividend and a split with a bare ticker: nothing to tell securities apart.
    body = f"""
      <Trades><Trade {bare} currency="GBP" tradeDate="20250110" buySell="BUY" quantity="1"
          tradePrice="80" netCash="-80" transactionID="1" /></Trades>
      <CashTransactions><CashTransaction {bare} type="Dividends" currency="GBP"
          dateTime="20250625" amount="1" transactionID="2" description="DIVIDEND" />
        <CashTransaction type="Dividends" currency="GBP" dateTime="20250626" amount="1"
          transactionID="3" description="DIVIDEND" /></CashTransactions>
      <CorporateActions><CorporateAction {bare} currency="GBP" type="FS" dateTime="20251015"
          quantity="6" actionID="A1" transactionID="4" /></CorporateActions>"""
    [st] = ibkr.parse(flex(statement(body=body)))
    assert {r.data["external_id"]: r.error for r in st.rows} == dict.fromkeys(
        ["1", "2", "3", "4"], ibkr.UNIDENTIFIED
    )
    # An exchange or a contract ID is enough.
    conid = parse_one(trade().replace(VUSA_ATTRS, f'{bare} conid="9990101"'))
    assert (conid.error, conid.data["listing"]) == (None, "IBKR:9990101")
    # An unidentified position makes the report incomplete.
    unnamed = EXPORT.replace(
        f'<OpenPosition accountId="U9990001" {VUSA_ATTRS}'.encode(),
        b'<OpenPosition accountId="U9990001" assetCategory="STK" symbol="VUSA"',
    )
    assert "Open Positions" in ibkr.parse(unnamed)[0].problems


def test_statement_level_problems() -> None:
    # Comments (or a DTD, refused by the parser) may come before the root.
    commented = b"<?xml version='1.0'?>\n<!-- generated -->\n" + EXPORT.split(b"\n", 1)[1]
    assert ibkr.is_flex_xml(commented)
    assert ibkr.parse(commented)[0].account_id == "U9990001"
    dtd = b'<?xml version="1.0"?><!DOCTYPE x><FlexQueryResponse></FlexQueryResponse>'
    assert ibkr.is_flex_xml(dtd)
    with pytest.raises(ImportFileError, match="DTD"):
        ibkr.parse(dtd)
    # An alias in place of the account number.
    with pytest.raises(ImportFileError, match="account alias"):
        ibkr.parse(flex(statement(account="My main account", body="")))
    # A malformed figure outside the rows is a file error, not a crash.
    bad = EXPORT.replace(b'position="12"', b'position="twelve"')
    with pytest.raises(ImportFileError, match="can't be read"):
        ibkr.parse(bad)
    # Sections the query doesn't have are None (nothing to compare), not empty.
    bare = flex(
        '<FlexStatement accountId="U9990001" fromDate="20250101" toDate="20251231"></FlexStatement>'
    )
    [st] = ibkr.parse(bare)
    assert (st.positions, st.cash) == (None, None)

    # Incomplete reports aren't compared as if they were complete.
    lots = EXPORT.replace(b'levelOfDetail="SUMMARY"', b'levelOfDetail="LOT"')
    [st] = ibkr.parse(lots)
    assert st.positions is None
    assert "no summary rows" in st.problems["Open Positions"]
    no_position = EXPORT.replace(b'position="12"', b"")
    assert "without a Position" in ibkr.parse(no_position)[0].problems["Open Positions"]
    no_ending = EXPORT.replace(b'endingCash="0.02356"', b"")
    [st] = ibkr.parse(no_ending)
    assert st.cash is None
    assert "without Ending Cash" in st.problems["Cash Report"]
    # The base summary is a converted total, not cash in the base currency.
    summary_only = re.sub(
        rb'<CashReportCurrency [^>]*currency="(GBP|USD)"[^>]*/>', b"", EXPORT, flags=re.S
    )
    [st] = ibkr.parse(summary_only)  # the statement has USD rows
    assert st.cash is None
    assert "Currency Breakout" in st.problems["Cash Report"]
    # IBKR leaves the breakout out when everything is in the base currency.
    gbp_only = re.sub(
        rb'<CashReportCurrency [^>]*currency="(GBP|USD)"[^>]*/>',
        b"",
        flex(statement(body=trade())),
        flags=re.S,
    )
    [st] = ibkr.parse(gbp_only)
    assert (st.cash, st.problems) == ({"GBP": "585.27"}, {})
    # A USD.GBP conversion's row says GBP, but it moves USD too.
    conversion = (
        '<Trades><Trade assetCategory="CASH" symbol="USD.GBP" currency="GBP" '
        'tradeDate="20250701" buySell="SELL" quantity="-100" proceeds="80" transactionID="8" />'
        "</Trades>"
    )
    with_fx = re.sub(
        rb'<CashReportCurrency [^>]*currency="(GBP|USD)"[^>]*/>',
        b"",
        flex(statement(body=conversion)),
        flags=re.S,
    )
    [st] = ibkr.parse(with_fx)
    assert st.cash is None
    assert "Currency Breakout" in st.problems["Cash Report"]


def test_conversions_into_the_same_currency_and_repeated_fees() -> None:
    same = (
        '<Trades><Trade assetCategory="CASH" symbol="GBP.GBP" currency="GBP" '
        'tradeDate="20250701" buySell="BUY" quantity="100" proceeds="-100" transactionID="7" />'
        "</Trades>"
    )
    assert parse_one(same).error == "currency pair GBP.GBP converts a currency into itself"

    # A charge repeated in the file (same ID) and one waiver: every copy is skipped.
    fee = (
        '<CashTransaction type="Other Fees" currency="GBP" dateTime="20250403;202000" '
        'amount="{}" transactionID="{}" description="EXAMPLE DATA FEE FOR APR 2025" />'
    )
    body = (
        "<CashTransactions>"
        + fee.format("-0.02", "51")
        + fee.format("-0.02", "51")
        + fee.format("0.02", "52")
        + fee.format("0.02", "52")
        + "</CashTransactions>"
    )
    [st] = ibkr.parse(flex(statement(body=body)))
    assert [(r.ignored, r.error) for r in st.rows] == [(ibkr.REVERSED_FEE, None)] * 4


def test_file_row_budget_and_same_day_order(monkeypatch: pytest.MonkeyPatch) -> None:
    # Counted over the whole file before rows are built, including other accounts' statements.
    monkeypatch.setattr(ibkr, "MAX_ROWS", 5)
    with pytest.raises(ImportFileError, match="more than 5 rows"):
        ibkr.parse(flex(statement(body=""), statement("U9990002")))
    monkeypatch.undo()

    # Same-day executions in time order, whatever their order in the file.
    body = (
        "<Trades>"
        + trade(dateTime="20250110;150000", buySell="BUY", transactionID="2")[8:-9]
        + trade(
            dateTime="20250110;100000",
            buySell="SELL",
            quantity="-5",
            proceeds="400",
            netCash="400",
            transactionID="1",
        )[8:-9]
        + "</Trades>"
    )
    [st] = ibkr.parse(flex(statement(body=body)))
    assert [r.data["external_id"] for r in st.rows] == ["1", "2"]
    assert st.untimed_days == []
    # Without times, the order of a day's trades in one instrument is flagged as a guess.
    untimed = body.replace('dateTime="20250110;100000"', "")
    [st] = ibkr.parse(flex(statement(body=untimed)))
    assert st.untimed_days == ["2025-01-10"]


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
    # Mapped per listing: lines sharing an ISIN (GBP and USD) are separate instruments.
    assert [u["key"] for u in preview["unmapped"]] == ["LSE:VUSA"]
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
    assert committed["created"] == 11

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
        ("GBP", Decimal("585")),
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


async def test_a_reversal_of_an_already_imported_fee_is_reported(
    client: AsyncClient, login_as: LoginAs
) -> None:
    """A sync that ran before IBKR waived a fee imported the charge; the later statement has
    both rows, and the waiver mustn't be silently skipped."""
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    charge_only = """<CashTransactions>
      <CashTransaction type="Deposits/Withdrawals" currency="GBP" dateTime="20250105"
          amount="1000" transactionID="2001" description="DEPOSIT" />
      <CashTransaction type="Other Fees" currency="GBP" dateTime="20250403;202000"
          amount="-0.02" transactionID="2005" description="EXAMPLE DATA FEE FOR APR 2025" />
    </CashTransactions>"""
    first = await upload_xml(client, a, flex(statement(body=charge_only)))
    await post_ok(client, f"/api/imports/{first['batch']['id']}/commit", {}, 200)

    preview = await upload_xml(client, a, EXPORT)
    by_id = {r["data"].get("external_id"): r for r in preview["rows"]}
    assert by_id["2005"]["status"] == "ignored"
    assert (by_id["2006"]["status"], by_id["2006"]["message"]) == (
        "error",
        "This reverses fee 2005, which an earlier import added: delete that fee from the ledger",
    )


async def test_reconciliation_needs_the_sections_and_tracked_cash(
    client: AsyncClient, login_as: LoginAs, monkeypatch: pytest.MonkeyPatch
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    # Trades only: the ledger doesn't track cash, which IBKR reports.
    preview = await upload_xml(client, a, flex(statement(body=trade())))
    warnings = preview["effect"]["warnings"]
    assert any(
        w.startswith("IBKR reports cash of GBP 584.996, USD 0.02356 on 31 Dec 2025")
        and "doesn't track this account's cash yet" in w
        for w in warnings
    ), warnings
    await client.delete(f"/api/imports/{preview['batch']['id']}")

    # No positions or cash sections: nothing compared, and the user is told why.
    bare = flex(
        '<FlexStatement accountId="U9990001" fromDate="20250101" toDate="20251231">'
        f"{trade()}</FlexStatement>"
    )
    preview = await upload_xml(client, a, bare)
    ibkr_notes = [w for w in preview["effect"]["warnings"] if "IBKR" in w or "section" in w]
    assert ibkr_notes == [
        "The statement has no Open Positions or Cash Report section, so it can't be compared "
        "with the ledger. Add the section to the Flex Query."
    ]
    await client.delete(f"/api/imports/{preview['batch']['id']}")

    # Expanded rows count against the import row limit, like CSV rows.
    monkeypatch.setattr("fireplan.portfolio.importing.MAX_ROWS", 5)
    error = await upload_xml(client, a, EXPORT, 422)
    assert error["detail"] == "The statement has more than 5 rows"


async def test_a_split_applies_before_a_same_day_sale(
    client: AsyncClient, login_as: LoginAs
) -> None:
    """Splits are effective from the start of their day, whatever order they were added in."""
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    instrument = (await make_instrument(client))["id"]
    await add_tx(client, a, type="buy", instrument_id=instrument, quantity="10", amount="-1000")
    day = {"trade_date": "2025-02-03", "instrument_id": instrument}
    await add_tx(client, a, type="sell", quantity="-10", amount="600", **day)
    await add_tx(client, a, type="split", quantity="10", amount="0", **day)
    holdings = (
        await client.get(f"/api/accounts/{a}/holdings", params={"as_of": "2025-02-03"})
    ).json()
    [holding] = holdings["holdings"]
    assert (Decimal(holding["quantity"]), Decimal(holding["book_cost_base"])) == (
        Decimal(10),
        Decimal(500),
    )


async def test_statement_checks_at_upload_preview_and_commit(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia", broker_account_id="U9990001"))["id"]
    # Two statements for one account: neither may be dropped silently.
    error = await upload_xml(client, a, flex(statement(), statement(body="")), 422)
    assert error["detail"] == "This file has more than one statement for the same IBKR account"

    # Two IBKR lines with one ISIN, one instrument here: compared as a total.
    gbp = await make_instrument(client, name="Example S&P 500 GBP", currency="GBP", isin=VUSA_ISIN)
    await make_instrument(client, name="Example S&P 500 USD", currency="USD", isin=VUSA_ISIN)
    await add_tx(client, a, type="deposit", amount="2000")
    await add_tx(client, a, type="buy", instrument_id=gbp["id"], quantity="15", amount="-1200")
    dividend = f"""<CashTransactions>
      <CashTransaction {VUSA_ATTRS} conid="9990101" type="Dividends" currency="USD"
          dateTime="20250625" amount="13" transactionID="4001" description="VUSA DIVIDEND" />
    </CashTransactions>"""
    two_lines = flex(statement(body=dividend)).replace(
        b"</OpenPositions>",
        f'<OpenPosition {VUSA_ATTRS} currency="USD" position="3" levelOfDetail="SUMMARY" />'
        "</OpenPositions>".encode(),
    )
    preview = await upload_xml(client, a, two_lines)
    warnings = preview["effect"]["warnings"]
    assert not any("units of" in w for w in warnings), warnings
    # The USD payment goes to the security's GBP listing, not the USD line.
    [row] = preview["rows"]
    assert row["instrument_id"] == gbp["id"], row

    # The account's IBKR ID changed after staging: the statement isn't its own any more.
    await client.patch(f"/api/accounts/{a}", json={"broker_account_id": "U9990009"})
    response = await client.post(f"/api/imports/{preview['batch']['id']}/commit", json={})
    assert response.status_code == 409
    assert "has changed since it was uploaded" in response.json()["detail"]

    # A statement without an end date can't be reconciled, and says so.
    await client.patch(f"/api/accounts/{a}", json={"broker_account_id": "U9990001"})
    undated = EXPORT.replace(b'toDate="20251231"', b"")
    notes = (await upload_xml(client, a, undated))["effect"]["warnings"]
    assert (
        "The statement has no end date (toDate), so it can't be compared with the ledger." in notes
    )


async def test_a_conversion_repeated_in_the_file_still_imports(
    client: AsyncClient, login_as: LoginAs
) -> None:
    await login_as(client)
    a = (await make_account(client, wrapper="gia"))["id"]
    fx = (
        '<Trade assetCategory="CASH" symbol="GBP.USD" currency="USD" tradeDate="20250701" '
        'buySell="BUY" quantity="100" proceeds="-125" transactionID="77" />'
    )
    preview = await upload_xml(client, a, flex(statement(body=f"<Trades>{fx}{fx}</Trades>")))
    assert sorted(r["status"] for r in preview["rows"]) == ["duplicate", "duplicate", "new", "new"]
    await client.delete(f"/api/imports/{preview['batch']['id']}")

    # One ID on two different pairs: three distinct legs, so none is imported.
    other = fx.replace("GBP.USD", "GBP.EUR").replace('currency="USD"', 'currency="EUR"')
    preview = await upload_xml(client, a, flex(statement(body=f"<Trades>{fx}{other}</Trades>")))
    rows = {(r["data"]["external_id"], r["status"]) for r in preview["rows"]}
    assert rows == {
        ("77:GBP", "error"),
        ("77:USD", "error"),
        ("77:EUR", "error"),
        ("77:GBP", "duplicate"),
    }, rows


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
