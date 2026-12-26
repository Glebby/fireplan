"""Interactive Brokers Flex Query statements (Activity Flex Query, XML). ADR 0008.

Layout (the query documented in `docs/ibkr-flex-setup.md`; dates yyyyMMdd, times after ";"):

    <FlexQueryResponse queryName="fireplan" type="AF">
      <FlexStatements count="1">
        <FlexStatement accountId="U1234567" fromDate="20250101" toDate="20251231" ...>
          <AccountInformation currency="GBP" ... />
          <CashReport><CashReportCurrency currency="GBP" endingCash="..." .../></CashReport>
          <OpenPositions><OpenPosition isin="..." position="..." .../></OpenPositions>
          <Trades><Trade assetCategory="STK" buySell="BUY" netCash="..." .../></Trades>
          <CorporateActions/> <CashTransactions/> <Transfers/> <SecuritiesInfo/>
        </FlexStatement>
      </FlexStatements>
    </FlexQueryResponse>

- One file may hold a statement per IBKR account. Each is staged into the fireplan account with
  that IBKR account ID (`accounts.broker_account_id`).
- Trades of shares, ETFs and funds are buys and sells. Their cash amount is IBKR's `netCash`
  (proceeds plus commission and taxes), so charges are part of the book cost. The price is in
  the trade currency.
- Currency trades (asset category CASH, e.g. symbol GBP.USD, including IBKR's automatic
  conversions) become a linked pair of `fx` rows; a commission on one is a fee.
- Cash transactions: deposits/withdrawals, broker and bond interest, dividends and payments in
  lieu (dividend on the instrument), withholding tax (fee on the instrument), other fees and
  commission adjustments (fee). A fee and its exact reversal on the same day (IBKR charges and
  waives market-data fees like that) are ignored rows.
- Forward and reverse splits (corporate actions FS/RS) are splits. Other corporate actions and
  transfers are error rows until a sample shows what they look like.
- IBKR's `transactionID` is unique per row and becomes `external_id`, so overlapping statements
  (and later scheduled syncs) dedupe.
- Instruments are matched by ISIN and exchange ticker (LSE listings: `VUSA` on LSEETF is Yahoo's
  `VUSA.L`); mappings are remembered under `instrument_symbols.source = 'ibkr'`.
- The statement's open positions and ending cash per currency are kept, and the preview compares
  them with the ledger on the statement's end date.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import defusedxml.ElementTree as defused
from defusedxml import DefusedXmlException
from fireplan.models import TransactionType
from fireplan.portfolio.importing import ImportFileError, ParsedRow, parse_date, parse_decimal
from fireplan.schemas.types import format_decimal

T = TransactionType

ROOT = "FlexQueryResponse"
_SNIFF = re.compile(rb"^\s*(<\?xml[^>]*\?>\s*)?<FlexQueryResponse[\s>]")

# Cash transaction types (IBKR's wording) and what they become.
_INTEREST = {
    "Broker Interest Received",
    "Broker Interest Paid",
    "Bond Interest Received",
    "Bond Interest Paid",
}
_DIVIDENDS = {"Dividends", "Payment In Lieu Of Dividends"}
_FEES = {"Other Fees", "Commission Adjustments", "Withholding Tax"}
_DEPOSITS = "Deposits/Withdrawals"
_SPLITS = {"FS", "RS"}
# Shares, ETFs (category STK) and mutual funds (FUND).
_SECURITIES = {"STK", "FUND"}

REVERSED_FEE = "Charged and reversed the same day; skipped"


def is_flex_xml(raw: bytes) -> bool:
    return bool(_SNIFF.match(raw.lstrip(b"\xef\xbb\xbf")[:2048]))


@dataclass
class Position:
    isin: str | None
    symbol: str | None
    ticker: str | None
    exchange: str | None
    name: str | None
    quantity: str
    currency: str | None

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class Statement:
    account_id: str
    from_date: date | None
    to_date: date | None
    base_currency: str | None
    rows: list[ParsedRow] = field(default_factory=list)
    positions: list[Position] = field(default_factory=list)
    cash: dict[str, str] = field(default_factory=dict)  # ending cash per currency

    def summary(self) -> dict[str, Any]:
        """What the preview needs later (kept on the import batch)."""
        return {
            "account_id": self.account_id,
            "from_date": self.from_date.isoformat() if self.from_date else None,
            "to_date": self.to_date.isoformat() if self.to_date else None,
            "base_currency": self.base_currency,
            "positions": [p.to_json() for p in self.positions],
            "cash": self.cash,
        }


def parse(raw: bytes) -> list[Statement]:
    """The file's statements. Raises `ImportFileError` if it isn't a readable Flex XML file."""
    try:
        root = defused.fromstring(raw, forbid_dtd=True)
    except DefusedXmlException as exc:
        raise ImportFileError(
            "This XML file declares a DTD or entities, which IBKR never does"
        ) from exc
    except ET.ParseError as exc:
        raise ImportFileError(f"This XML file can't be read ({exc})") from exc
    if root.tag != ROOT:
        raise ImportFileError("This isn't an IBKR Flex Query file")
    statements = [_statement(el) for el in root.iter("FlexStatement")]
    if not statements:
        raise ImportFileError("The file has no statements (did the Flex Query run fail?)")
    return statements


# --- helpers ------------------------------------------------------------------------------


def _attr(el: ET.Element, name: str) -> str | None:
    value = (el.get(name) or "").strip()
    return value or None


def _date(text: str | None) -> date:
    """yyyyMMdd (as configured), optionally with a time after ';', ',' or a space; other
    common date formats are accepted too."""
    if not text:
        raise ValueError("no date")
    return parse_date(re.split(r"[;, ]", text.strip(), maxsplit=1)[0], None)


def _optional_date(text: str | None) -> date | None:
    try:
        return _date(text)
    except ValueError:
        return None


def _decimal(el: ET.Element, name: str) -> Decimal | None:
    return parse_decimal(_attr(el, name))


def _exchange(listing: str | None) -> str | None:
    """IBKR's listing exchange as fireplan names it: London's LSE, LSEETF, ... are "LSE"."""
    if not listing:
        return None
    return "LSE" if listing.upper().startswith("LSE") else listing.upper()


# The attributes kept with a staged row (shown in the preview); IBKR sends dozens more.
_RAW_KEYS = (
    "type",
    "assetCategory",
    "symbol",
    "description",
    "isin",
    "listingExchange",
    "currency",
    "tradeDate",
    "dateTime",
    "buySell",
    "quantity",
    "tradePrice",
    "proceeds",
    "ibCommission",
    "ibCommissionCurrency",
    "taxes",
    "netCash",
    "amount",
    "notes",
    "transactionID",
)


def _raw(el: ET.Element) -> dict[str, str]:
    raw = {"section": el.tag}
    raw.update({k: v for k in _RAW_KEYS if (v := el.get(k) or "")})
    return raw


def _instrument(el: ET.Element) -> dict[str, Any]:
    symbol = _attr(el, "symbol")
    return {
        "isin": (_attr(el, "isin") or "").upper() or None,
        "symbol": symbol,
        "ticker": symbol.upper()[:20] if symbol else None,
        "exchange": _exchange(_attr(el, "listingExchange")),
        "name": (_attr(el, "description") or "")[:200] or None,
    }


def _money(value: Decimal) -> str:
    return format_decimal(value)


# --- statement ----------------------------------------------------------------------------


def _statement(el: ET.Element) -> Statement:
    account = _attr(el, "accountId")
    if not account:
        raise ImportFileError("A statement has no account ID")
    info = el.find("AccountInformation")
    base = _attr(info, "currency") if info is not None else None
    st = Statement(
        account_id=account,
        from_date=_optional_date(_attr(el, "fromDate")),
        to_date=_optional_date(_attr(el, "toDate")),
        base_currency=base,
    )
    items: list[tuple[date | None, ParsedRow]] = []
    for trade in el.iter("Trade"):
        items.extend(_trade(trade))
    items.extend(_cash_transactions(el.iter("CashTransaction")))
    items.extend(_corporate_actions(el.iter("CorporateAction")))
    for transfer in el.iter("Transfer"):
        items.append(
            (
                _optional_date(_attr(transfer, "date") or _attr(transfer, "dateTime")),
                ParsedRow(
                    0,
                    {"raw": _raw(transfer), **_instrument(transfer)},
                    error="IBKR transfers aren't supported yet",
                ),
            )
        )
    items.sort(key=lambda item: item[0] or date.min)
    for n, (_, row) in enumerate(items, start=1):
        row.row_number = n
        st.rows.append(row)

    for pos in el.iter("OpenPosition"):
        if (_attr(pos, "levelOfDetail") or "SUMMARY").upper() != "SUMMARY":
            continue
        quantity = _decimal(pos, "position")
        if quantity is None:
            continue
        inst = _instrument(pos)
        st.positions.append(
            Position(
                isin=inst["isin"],
                symbol=inst["symbol"],
                ticker=inst["ticker"],
                exchange=inst["exchange"],
                name=inst["name"],
                quantity=format_decimal(quantity),
                currency=_attr(pos, "currency"),
            )
        )
    st.cash = _ending_cash(el.iter("CashReportCurrency"), base)
    return st


def _ending_cash(rows: Iterable[ET.Element], base: str | None) -> dict[str, str]:
    """Ending cash per currency. Single-currency statements may only have the base summary."""
    per_currency: dict[str, str] = {}
    summary: str | None = None
    for row in rows:
        currency, ending = _attr(row, "currency"), _decimal(row, "endingCash")
        if currency is None or ending is None:
            continue
        if currency == "BASE_SUMMARY":
            summary = format_decimal(ending)
        elif re.fullmatch(r"[A-Z]{3}", currency):
            per_currency[currency] = format_decimal(ending)
    if not per_currency and summary is not None and base:
        per_currency[base] = summary
    return per_currency


# --- trades -------------------------------------------------------------------------------


def _trade(el: ET.Element) -> list[tuple[date | None, ParsedRow]]:
    raw = _raw(el)
    category = (_attr(el, "assetCategory") or "").upper()
    side = (_attr(el, "buySell") or "").upper()
    tid = _attr(el, "transactionID")
    try:
        day = _date(_attr(el, "tradeDate") or _attr(el, "dateTime"))
    except ValueError as exc:
        return [(None, ParsedRow(0, {"raw": raw}, error=str(exc)))]
    # The date and instrument are shown for error and ignored rows too.
    data: dict[str, Any] = {
        "raw": raw,
        **_instrument(el),
        "external_id": tid,
        "trade_date": day.isoformat(),
    }
    if "(CA." in side:
        return [(day, ParsedRow(0, data, ignored="Cancelled trade; skipped"))]
    if category == "CASH":
        return [(day, row) for row in _fx_trade(el, raw, day, tid)]
    try:
        if category not in _SECURITIES:
            raise ValueError(f"IBKR asset category {category or '?'} isn't supported yet")
        if side not in ("BUY", "SELL"):
            raise ValueError(f"unknown trade side '{side}'")
        quantity = _decimal(el, "quantity")
        if not quantity:
            raise ValueError("no quantity")
        currency = _attr(el, "currency")
        if not currency:
            raise ValueError("no currency")
        commission_currency = _attr(el, "ibCommissionCurrency")
        if commission_currency and commission_currency != currency and _decimal(el, "ibCommission"):
            raise ValueError(
                f"commission in {commission_currency} on a {currency} trade isn't supported yet"
            )
        amount = _decimal(el, "netCash")
        if amount is None:
            amount = sum(
                (_decimal(el, k) or Decimal(0) for k in ("proceeds", "ibCommission", "taxes")),
                Decimal(0),
            )
        tx = T.BUY if side == "BUY" else T.SELL
        quantity = abs(quantity) if tx is T.BUY else -abs(quantity)
        price = _decimal(el, "tradePrice")
        data.update(
            type=tx.value,
            trade_date=day.isoformat(),
            quantity=format_decimal(quantity),
            price=format_decimal(abs(price)) if price else None,
            price_currency=currency,
            amount=_money(amount),
            currency=currency,
            description=data["name"],
        )
        return [(day, ParsedRow(0, data))]
    except ValueError as exc:
        return [(day, ParsedRow(0, data, error=str(exc)[:300]))]


def _fx_trade(el: ET.Element, raw: dict[str, str], day: date, tid: str | None) -> list[ParsedRow]:
    """A currency trade: symbol BASE.QUOTE, quantity in BASE (signed), proceeds in QUOTE."""
    symbol = _attr(el, "symbol") or ""
    pair = re.fullmatch(r"([A-Z]{3})\.([A-Z]{3})", symbol)
    automatic = "AFx" in (_attr(el, "notes") or "").split(";")
    label = f"{'Automatic currency' if automatic else 'Currency'} conversion {symbol}"
    base_row: dict[str, Any] = {"raw": raw, "description": label, "trade_date": day.isoformat()}
    try:
        if not pair:
            raise ValueError(f"unknown currency pair '{symbol}'")
        base, quote = pair.groups()
        if (_attr(el, "currency") or quote) != quote:
            raise ValueError(f"currency pair {symbol} with proceeds in {_attr(el, 'currency')}")
        quantity, proceeds = _decimal(el, "quantity"), _decimal(el, "proceeds")
        if not quantity or not proceeds:
            raise ValueError("no quantity or proceeds")
        if (quantity > 0) == (proceeds > 0):
            raise ValueError("the two sides of the conversion have the same sign")
    except ValueError as exc:
        return [ParsedRow(0, base_row, error=str(exc)[:300])]

    def leg(currency: str, amount: Decimal) -> ParsedRow:
        return ParsedRow(
            0,
            {
                **base_row,
                "type": T.FX.value,
                "trade_date": day.isoformat(),
                "amount": _money(amount),
                "currency": currency,
                "external_id": f"{tid}:{currency}" if tid else None,
                "link": tid or f"{day.isoformat()}:{symbol}:{quantity}",
            },
        )

    rows = [leg(base, quantity), leg(quote, proceeds)]
    commission = _decimal(el, "ibCommission")
    if commission:
        currency = _attr(el, "ibCommissionCurrency") or quote
        rows.append(
            ParsedRow(
                0,
                {
                    "raw": raw,
                    "type": T.FEE.value,
                    "trade_date": day.isoformat(),
                    "amount": _money(-abs(commission)),
                    "currency": currency,
                    "external_id": f"{tid}:commission" if tid else None,
                    "description": f"Commission on {label.lower()}",
                },
            )
        )
    return rows


# --- cash transactions --------------------------------------------------------------------


def _cash_transactions(elements: Iterable[ET.Element]) -> list[tuple[date | None, ParsedRow]]:
    out: list[tuple[date | None, ParsedRow]] = []
    fees: list[tuple[ParsedRow, Decimal]] = []
    for el in elements:
        kind = _attr(el, "type") or ""
        raw = _raw(el)
        data: dict[str, Any] = {
            "raw": raw,
            "external_id": _attr(el, "transactionID"),
            "description": (_attr(el, "description") or "")[:300] or None,
        }
        day: date | None = None
        try:
            day = _date(_attr(el, "dateTime") or _attr(el, "settleDate"))
            data["trade_date"] = day.isoformat()
            amount = _decimal(el, "amount")
            currency = _attr(el, "currency")
            if amount is None or not currency:
                raise ValueError("no amount or currency")
            data.update(trade_date=day.isoformat(), amount=_money(amount), currency=currency)
            if kind == _DEPOSITS:
                data["type"] = (T.DEPOSIT if amount > 0 else T.WITHDRAWAL).value
            elif kind in _INTEREST:
                data["type"] = T.INTEREST.value
            elif kind in _DIVIDENDS:
                data.update(_instrument(el), type=T.DIVIDEND.value)
                if amount < 0:
                    raise ValueError("a negative dividend (a reversal?) isn't supported yet")
            elif kind in _FEES:
                if kind == "Withholding Tax":
                    data.update(_instrument(el))
                data["type"] = T.FEE.value
                row = ParsedRow(0, data)
                fees.append((row, amount))
                out.append((day, row))
                continue
            else:
                raise ValueError(f"IBKR cash transaction type '{kind}' isn't supported yet")
            out.append((day, ParsedRow(0, data)))
        except ValueError as exc:
            out.append((day, ParsedRow(0, data, error=str(exc)[:300])))
    _net_reversed_fees(fees)
    return out


def _net_reversed_fees(fees: list[tuple[ParsedRow, Decimal]]) -> None:
    """A fee and its exact reversal (same day, currency and description) are both ignored. Any
    positive fee left over is an error: a fee is never positive in the ledger."""
    open_charges: dict[tuple[Any, ...], list[ParsedRow]] = defaultdict(list)
    for row, amount in fees:
        if amount < 0:
            open_charges[_fee_key(row, -amount)].append(row)
    for row, amount in fees:
        if amount <= 0:
            continue
        charges = open_charges.get(_fee_key(row, amount))
        if charges:
            charge = charges.pop()
            charge.ignored = row.ignored = REVERSED_FEE
        else:
            row.error = "a positive fee (a refund?) isn't supported yet"


def _fee_key(row: ParsedRow, size: Decimal) -> tuple[Any, ...]:
    d = row.data
    return (d.get("trade_date"), d.get("currency"), d.get("description"), d.get("isin"), size)


# --- corporate actions --------------------------------------------------------------------


def _corporate_actions(elements: Iterable[ET.Element]) -> list[tuple[date | None, ParsedRow]]:
    rows: list[tuple[date | None, ParsedRow, str | None, str | None]] = []
    for el in elements:
        kind = (_attr(el, "type") or "").upper()
        data: dict[str, Any] = {
            "raw": _raw(el),
            **_instrument(el),
            "external_id": _attr(el, "transactionID"),
            "description": (_attr(el, "description") or "")[:300] or None,
        }
        day: date | None = None
        try:
            day = _date(_attr(el, "dateTime") or _attr(el, "reportDate"))
            data["trade_date"] = day.isoformat()
            if kind not in _SPLITS:
                raise ValueError(f"IBKR corporate action '{kind or '?'}' isn't supported yet")
            quantity = _decimal(el, "quantity")
            if not quantity:
                raise ValueError("a split without a change in units")
            data.update(
                type=T.SPLIT.value,
                trade_date=day.isoformat(),
                quantity=format_decimal(quantity),
                amount="0",
                currency=_attr(el, "currency") or "GBP",
            )
            rows.append((day, ParsedRow(0, data), _attr(el, "actionID"), data["isin"]))
        except ValueError as exc:
            rows.append((day, ParsedRow(0, data, error=str(exc)[:300]), None, None))
    # A split that moves the units to a new ISIN is a conversion, not a split.
    isins: dict[str, set[str | None]] = defaultdict(set)
    for _, _, action, isin in rows:
        if action:
            isins[action].add(isin)
    for _, row, action, _ in rows:
        if action and len(isins[action]) > 1 and row.error is None:
            row.error = "this split changes the ISIN, which isn't supported yet"
    return [(day, row) for day, row, _, _ in rows]
