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

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import defusedxml.ElementTree as defused
from defusedxml import DefusedXmlException
from fireplan.models import TransactionType
from fireplan.portfolio.importing import (
    MAX_ABS_VALUE,
    MAX_ROWS,
    ImportFileError,
    ParsedRow,
    parse_date,
    parse_decimal,
)
from fireplan.schemas.types import format_decimal

T = TransactionType

ROOT = "FlexQueryResponse"
# Detection only: an XML document whose start mentions the Flex root. The parser then checks
# the root element properly (comments, a declaration or a DTD may come first).
_ROOT_TAG = re.compile(rb"<FlexQueryResponse[\s>/]")
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{1,32}")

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
UNIDENTIFIED = (
    "the security has no ISIN, Conid or Listing Exchange (add them to the query): a ticker "
    "alone doesn't identify it"
)
NO_COMMISSION_CURRENCY = "a commission without its currency (add Commission Currency to the query)"
NO_TRANSACTION_ID = "no Transaction ID (add it to the query): rows are deduplicated by it"
_ROW_TAGS = frozenset({"Trade", "CashTransaction", "CorporateAction", "Transfer"})


def row_key(data: dict[str, Any]) -> str | None:
    """Identifies a staged IBKR row across statements (for the sync's holds and remembered
    skips): a hash of its transaction (or action) ID, else of its raw attributes. Both FX legs
    of a currency trade share their trade's key."""
    raw = data.get("raw") or {}
    key = next((f"{a}:{raw[a]}" for a in ("transactionID", "actionID") if raw.get(a)), None)
    if key is None and raw:
        key = "raw:" + json.dumps(raw, sort_keys=True)
    return hashlib.sha256(key.encode()).hexdigest() if key else None


def is_flex_xml(raw: bytes) -> bool:
    head = raw.removeprefix(b"\xef\xbb\xbf").lstrip()[:4096]
    return head.startswith(b"<") and bool(_ROOT_TAG.search(head))


@dataclass
class Position:
    isin: str | None
    symbol: str | None
    listing: str | None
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
    # None when the query has no such section, or it's incomplete (`problems` says why): there
    # is nothing reliable to compare with then.
    positions: list[Position] | None = None
    cash: dict[str, str] | None = None  # ending cash per currency
    # Section label ("Open Positions", "Cash Report") -> why it can't be compared.
    problems: dict[str, str] = field(default_factory=dict)
    # Days (ISO) whose same-instrument trades can't be ordered: some have no Date/Time.
    untimed_days: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        """What the preview needs later (kept on the import batch)."""
        return {
            "account_id": self.account_id,
            "from_date": self.from_date.isoformat() if self.from_date else None,
            "to_date": self.to_date.isoformat() if self.to_date else None,
            "base_currency": self.base_currency,
            "positions": None if self.positions is None else [p.to_json() for p in self.positions],
            "cash": self.cash,
            "problems": self.problems,
            "untimed_days": self.untimed_days,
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
    # A row budget for the whole file before any row is built (short elements are cheap to
    # send; each becomes staged rows).
    elements = sum(1 for el in root.iter() if el.tag in _ROW_TAGS)
    if elements > MAX_ROWS:
        raise ImportFileError(f"The file has more than {MAX_ROWS:,} rows")
    try:
        statements = [_statement(el) for el in root.iter("FlexStatement")]
    except ImportFileError:
        raise
    except ValueError as exc:  # a malformed figure outside the rows (positions, cash)
        raise ImportFileError(f"The statement can't be read: {exc}") from exc
    if not statements:
        raise ImportFileError("The file has no statements (did the Flex Query run fail?)")
    return statements


# --- helpers ------------------------------------------------------------------------------


def _attr(el: ET.Element, name: str) -> str | None:
    value = (el.get(name) or "").strip()
    return value or None


WRONG_DATE_FORMAT = (
    "dates must be yyyyMMdd (or yyyy-MM-dd): set the Flex Query's date format to yyyyMMdd"
)


def _date(text: str | None) -> date:
    """yyyyMMdd as configured (yyyy-MM-dd accepted), optionally with a time after ';', ',' or a
    space. Day- or month-first dates are refused: IBKR offers both, and they're ambiguous."""
    if not text:
        raise ValueError("no date")
    day = re.split(r"[;, T]", text.strip(), maxsplit=1)[0]
    for fmt in ("%Y%m%d", "%Y-%m-%d"):
        if re.fullmatch(r"\d{8}" if fmt == "%Y%m%d" else r"\d{4}-\d{2}-\d{2}", day):
            return parse_date(day, fmt)
    raise ValueError(WRONG_DATE_FORMAT)


def _optional_date(text: str | None) -> date | None:
    try:
        return _date(text)
    except ValueError:
        return None


def _time_seconds(text: str | None) -> int | None:
    """Seconds since midnight from an IBKR dateTime (e.g. '20250601;143000' -> 52200)."""
    if not text:
        return None
    parts = re.split(r"[;, T]", text.strip(), maxsplit=2)
    if len(parts) < 2:
        return None
    t = parts[1].replace(":", "")
    if len(t) < 6 or not t[:6].isdigit():
        return None
    h, m, s = int(t[:2]), int(t[2:4]), int(t[4:6])
    if not (0 <= h <= 23 and 0 <= m <= 59 and 0 <= s <= 59):
        return None
    return h * 3600 + m * 60 + s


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


@dataclass(frozen=True)
class Security:
    """A security's own details (the SecuritiesInfo section), by conid and ISIN."""

    name: str | None
    currency: str | None


Securities = dict[str, Security]


def _securities(el: ET.Element) -> Securities:
    out: Securities = {}
    for info in el.iter("SecurityInfo"):
        security = Security(
            (_attr(info, "description") or "")[:200] or None, _attr(info, "currency")
        )
        for key in (_attr(info, "conid"), (_attr(info, "isin") or "").upper()):
            if key:
                out.setdefault(key, security)
    return out


def _instrument(el: ET.Element, securities: Securities | None = None) -> dict[str, Any]:
    """The row's security: ISIN, ticker and exchange (identifiers), and a mapping key.

    The key (`symbol`) is exchange-qualified ("LSE:VUSA"), or IBKR's contract ID without an
    exchange, so equal tickers on different exchanges never share a mapping. For rows about a
    payment (dividends, taxes, corporate actions) `securities` gives the security's own name and
    listing currency; the row's description and currency are the payment's."""
    ticker = (_attr(el, "symbol") or "").upper()[:20] or None
    exchange = _exchange(_attr(el, "listingExchange"))
    conid = _attr(el, "conid")
    isin = (_attr(el, "isin") or "").upper() or None
    # A bare ticker identifies nothing (unrelated securities share tickers): no key then.
    if ticker and exchange:
        key: str | None = f"{exchange}:{ticker}"
    elif conid:
        key = f"IBKR:{conid}"
    else:
        key = None
    out: dict[str, Any] = {
        "isin": isin,
        "symbol": key,
        # The listing, so lines sharing an ISIN (GBP and USD) are mapped separately.
        "listing": key,
        "ticker": ticker,
        "exchange": exchange,
        "conid": conid,
        "name": (_attr(el, "description") or "")[:200] or None,
    }
    if securities is not None:
        security = securities.get(conid or "") or securities.get(isin or "")
        out["name"] = security.name if security else None
        if security and security.currency:
            out["price_currency"] = security.currency
    return out


def _has_security(el: ET.Element) -> bool:
    return any(_attr(el, k) for k in ("isin", "conid", "symbol"))


def _require_security(data: dict[str, Any]) -> None:
    if not (data.get("isin") or data.get("listing")):
        raise ValueError(UNIDENTIFIED)


def _money(value: Decimal) -> str:
    return format_decimal(value)


# --- statement ----------------------------------------------------------------------------


def _statement(el: ET.Element) -> Statement:
    account = _attr(el, "accountId")
    if not account:
        raise ImportFileError("A statement has no account ID")
    if not _ACCOUNT_ID.fullmatch(account):
        raise ImportFileError(
            "A statement's account ID isn't an IBKR account number (an alias?): set the Flex "
            "Query's 'Display account alias in place of account ID' to No"
        )
    info = el.find("AccountInformation")
    base = _attr(info, "currency") if info is not None else None
    st = Statement(
        account_id=account.upper(),
        from_date=_optional_date(_attr(el, "fromDate")),
        to_date=_optional_date(_attr(el, "toDate")),
        base_currency=base,
    )
    securities = _securities(el)
    items: list[tuple[date | None, ParsedRow]] = []
    for trade in el.iter("Trade"):
        items.extend(_trade(trade))
    items.extend(_cash_transactions(el.iter("CashTransaction"), securities))
    items.extend(_corporate_actions(el.iter("CorporateAction"), securities))
    for transfer in el.iter("Transfer"):
        items.append(
            (
                _optional_date(_attr(transfer, "date") or _attr(transfer, "dateTime")),
                ParsedRow(
                    0,
                    {"raw": _raw(transfer), **_instrument(transfer, securities)},
                    error="IBKR transfers aren't supported yet",
                ),
            )
        )
    # By date; a split comes first on its day (it's effective from the start of the day), as
    # in the ledger's replay; then by time (yyyyMMdd;HHmmss sorts as text). Committing keeps
    # this order within a day.
    items.sort(
        key=lambda item: (
            item[0] or date.min,
            item[1].data.get("type") != T.SPLIT.value,
            item[1].data.get("raw", {}).get("dateTime", ""),
        )
    )
    for n, (_, row) in enumerate(items, start=1):
        row.row_number = n
        st.rows.append(row)
    st.untimed_days = _untimed_days(st.rows)

    if el.find("OpenPositions") is not None:
        try:
            st.positions = _positions(el)
        except _Incomplete as exc:
            st.problems["Open Positions"] = str(exc)
    if el.find("CashReport") is not None:
        try:
            st.cash = _ending_cash(el, base)
        except _Incomplete as exc:
            st.problems["Cash Report"] = str(exc)
    return st


def _untimed_days(rows: list[ParsedRow]) -> list[str]:
    """Days with several trades in one instrument, some without an execution time: their order
    (which affects the pooled book cost) can't be known."""
    trades: dict[tuple[Any, Any], list[ParsedRow]] = defaultdict(list)
    for row in rows:
        d = row.data
        if row.error is None and d.get("type") in (T.BUY.value, T.SELL.value):
            trades[(d.get("trade_date"), d.get("isin") or d.get("symbol"))].append(row)
    return sorted(
        {
            day
            for (day, _), same in trades.items()
            if len(same) > 1 and any(";" not in r.data["raw"].get("dateTime", "") for r in same)
        }
    )


class _Incomplete(Exception):
    pass


def _positions(el: ET.Element) -> list[Position]:
    positions: list[Position] = []
    rows = list(el.iter("OpenPosition"))
    summary = [p for p in rows if (_attr(p, "levelOfDetail") or "SUMMARY").upper() == "SUMMARY"]
    if rows and not summary:
        raise _Incomplete(
            "The Open Positions section has no summary rows (set its level of detail to Summary)"
        )
    for pos in summary:
        quantity = _decimal(pos, "position")
        if quantity is None:
            raise _Incomplete(
                "The Open Positions section has rows without a Position (add the field)"
            )
        inst = _instrument(pos)
        if not (inst["isin"] or inst["listing"]):
            raise _Incomplete(f"The Open Positions section has a row where {UNIDENTIFIED}")
        positions.append(
            Position(
                isin=inst["isin"],
                symbol=inst["symbol"],
                listing=inst["listing"],
                ticker=inst["ticker"],
                exchange=inst["exchange"],
                name=inst["name"],
                quantity=format_decimal(quantity),
                currency=_attr(pos, "currency"),
            )
        )
    return positions


def _ending_cash(el: ET.Element, base: str | None) -> dict[str, str]:
    """Ending cash per currency. The base summary is a total converted across currencies, so
    it stands in for the per-currency rows only for a single-currency statement: IBKR leaves
    them out when everything happened in the base currency."""
    per_currency: dict[str, str] = {}
    summary: Decimal | None = None
    for row in el.iter("CashReportCurrency"):
        currency = _attr(row, "currency")
        if currency == "BASE_SUMMARY":
            summary = _decimal(row, "endingCash")
            continue
        if currency is None or not re.fullmatch(r"[A-Z]{3}", currency):
            continue
        ending = _decimal(row, "endingCash")
        if ending is None:
            raise _Incomplete("The Cash Report has rows without Ending Cash (add the field)")
        per_currency[currency] = format_decimal(ending)
    if per_currency:
        return per_currency
    currencies = {
        _attr(row, "currency") for tag in ("Trade", "CashTransaction") for row in el.iter(tag)
    }
    # A conversion's row has only the quote currency, but moves cash in both.
    for trade in el.iter("Trade"):
        if (_attr(trade, "assetCategory") or "").upper() == "CASH":
            currencies.update((_attr(trade, "symbol") or "").split("."))
    if summary is not None and base and currencies <= {base}:
        return {base: format_decimal(summary)}
    raise _Incomplete(
        "The Cash Report has no per-currency rows (tick its Currency Breakout option)"
    )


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
    dt = _attr(el, "dateTime")
    exec_order = _time_seconds(dt)
    data: dict[str, Any] = {
        "raw": raw,
        **_instrument(el),
        "external_id": tid,
        "trade_date": day.isoformat(),
    }
    if exec_order is not None:
        data["execution_order"] = exec_order
    if "(CA." in side:
        return [(day, ParsedRow(0, data, ignored="Cancelled trade; skipped"))]
    if category == "CASH":
        return [(day, row) for row in _fx_trade(el, raw, day, tid, exec_order)]
    try:
        if not tid:
            raise ValueError(NO_TRANSACTION_ID)
        if category not in _SECURITIES:
            raise ValueError(f"IBKR asset category {category or '?'} isn't supported yet")
        _require_security(data)
        if side not in ("BUY", "SELL"):
            raise ValueError(f"unknown trade side '{side}'")
        quantity = _decimal(el, "quantity")
        if not quantity:
            raise ValueError("no quantity")
        currency = _attr(el, "currency")
        if not currency:
            raise ValueError("no currency")
        commission_currency = _attr(el, "ibCommissionCurrency")
        has_commission = bool(_decimal(el, "ibCommission"))
        if commission_currency and commission_currency != currency and has_commission:
            raise ValueError(
                f"commission in {commission_currency} on a {currency} trade isn't supported yet"
            )
        amount = _decimal(el, "netCash")
        if amount is None:
            proceeds = _decimal(el, "proceeds")
            if proceeds is None:
                raise ValueError("the trade has no Net Cash or Proceeds (add them to the query)")
            if has_commission and not commission_currency:
                # Net Cash is in the trade's currency; a commission may not be.
                raise ValueError(NO_COMMISSION_CURRENCY)
            amount = proceeds + sum(
                (_decimal(el, k) or Decimal(0) for k in ("ibCommission", "taxes")), Decimal(0)
            )
            if abs(amount) >= MAX_ABS_VALUE:
                raise ValueError("the trade's amount is too large")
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


def _fx_trade(
    el: ET.Element, raw: dict[str, str], day: date, tid: str | None, exec_order: int | None = None
) -> list[ParsedRow]:
    """A currency trade: symbol BASE.QUOTE, quantity in BASE (signed), proceeds in QUOTE."""
    symbol = _attr(el, "symbol") or ""
    pair = re.fullmatch(r"([A-Z]{3})\.([A-Z]{3})", symbol)
    automatic = "AFx" in (_attr(el, "notes") or "").split(";")
    label = f"{'Automatic currency' if automatic else 'Currency'} conversion {symbol}"
    base_row: dict[str, Any] = {"raw": raw, "description": label, "trade_date": day.isoformat()}
    if exec_order is not None:
        base_row["execution_order"] = exec_order
    try:
        if not tid:  # the legs are also linked by it
            raise ValueError(NO_TRANSACTION_ID)
        if not pair:
            raise ValueError(f"unknown currency pair '{symbol}'")
        base, quote = pair.groups()
        if base == quote:  # both legs would share one external ID
            raise ValueError(f"currency pair {symbol} converts a currency into itself")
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
                "external_id": f"{tid}:{currency}",
                "link": tid,
            },
        )

    rows = [leg(base, quantity), leg(quote, proceeds)]
    try:
        commission = _decimal(el, "ibCommission")
    except ValueError as exc:
        return [ParsedRow(0, base_row, error=str(exc)[:300])]
    if commission:
        # Signed as IBKR reports it: a positive commission (a credit) is refused by the ledger
        # rather than turned into a charge.
        commission_currency = _attr(el, "ibCommissionCurrency")
        fee_data: dict[str, Any] = {
            "raw": raw,
            "type": T.FEE.value,
            "trade_date": day.isoformat(),
            "amount": _money(commission),
            "currency": commission_currency,
            "external_id": f"{tid}:commission",
            "description": f"Commission on {label.lower()}",
        }
        if exec_order is not None:
            fee_data["execution_order"] = exec_order
        rows.append(
            ParsedRow(
                0,
                fee_data,
                # Either side's currency is possible: don't guess which balance it hits.
                error=None if commission_currency else NO_COMMISSION_CURRENCY,
            )
        )
    return rows


# --- cash transactions --------------------------------------------------------------------


def _cash_transactions(
    elements: Iterable[ET.Element], securities: Securities
) -> list[tuple[date | None, ParsedRow]]:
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
            dt = _attr(el, "dateTime")
            day = _date(dt or _attr(el, "settleDate"))
            data["trade_date"] = day.isoformat()
            exec_order = _time_seconds(dt)
            if exec_order is not None:
                data["execution_order"] = exec_order
            amount = _decimal(el, "amount")
            currency = _attr(el, "currency")
            if amount is None or not currency:
                raise ValueError("no amount or currency")
            if not data["external_id"]:
                raise ValueError(NO_TRANSACTION_ID)
            data.update(trade_date=day.isoformat(), amount=_money(amount), currency=currency)
            if kind == _DEPOSITS:
                data["type"] = (T.DEPOSIT if amount > 0 else T.WITHDRAWAL).value
            elif kind in _INTEREST:
                data["type"] = T.INTEREST.value
            elif kind in _DIVIDENDS:
                data.update(_instrument(el, securities), type=T.DIVIDEND.value)
                _require_security(data)
                if amount < 0:
                    raise ValueError("a negative dividend (a reversal?) isn't supported yet")
            elif kind in _FEES:
                # Tax on a security's income is on that security; tax on credit interest has
                # no security and stays an account-level fee.
                if kind == "Withholding Tax" and _has_security(el):
                    data.update(_instrument(el, securities))
                    _require_security(data)
                data["type"] = T.FEE.value
                data["cash_fee"] = True  # paired with reversals again across files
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


def net_reversed_fees(rows: Iterable[ParsedRow]) -> None:
    """Pairs fees with their reversals again over several statements' rows: each statement
    paired its own, but a charge may be in one file and its reversal in another, or identical
    charges paired differently. Each fee (by transaction ID) is paired once for the batch."""
    fees: list[tuple[ParsedRow, Decimal]] = []
    for row in rows:
        if row.data.get("cash_fee"):
            row.ignored = None
            row.error = None
            row.data.pop("reverses", None)
            fees.append((row, Decimal(row.data["amount"])))
    _net_reversed_fees(fees)


def _net_reversed_fees(fees: list[tuple[ParsedRow, Decimal]]) -> None:
    """A fee and its exact reversal (same day, currency and description) are both ignored. Any
    positive fee left over is an error: a fee is never positive in the ledger."""
    # Paired by transaction ID: a row repeated in the file (same ID) shares its original's fate.
    copies: dict[Any, list[ParsedRow]] = defaultdict(list)
    distinct: list[tuple[ParsedRow, Decimal]] = []
    for row, amount in fees:
        tid = row.data.get("external_id")
        if not copies[tid]:
            distinct.append((row, amount))
        copies[tid].append(row)
    open_charges: dict[tuple[Any, ...], list[ParsedRow]] = defaultdict(list)
    for row, amount in distinct:
        if amount < 0:
            open_charges[_fee_key(row, -amount)].append(row)
    for row, amount in distinct:
        if amount <= 0:
            continue
        reversal = copies[row.data.get("external_id")]
        charges = open_charges.get(_fee_key(row, amount))
        if charges:
            charge = charges.pop()
            for copy in copies[charge.data.get("external_id")]:
                copy.ignored = REVERSED_FEE
            for copy in reversal:
                copy.ignored = REVERSED_FEE
                # If the charge was imported earlier (before its reversal existed), the
                # reversal isn't ignorable: resolution reports it (`importing.resolve`).
                copy.data["reverses"] = charge.data.get("external_id")
        else:
            for copy in reversal:
                copy.error = "a positive fee (a refund?) isn't supported yet"


def _fee_key(row: ParsedRow, size: Decimal) -> tuple[Any, ...]:
    d = row.data
    return (d.get("trade_date"), d.get("currency"), d.get("description"), d.get("isin"), size)


# --- corporate actions --------------------------------------------------------------------


def _corporate_actions(
    elements: Iterable[ET.Element], securities: Securities
) -> list[tuple[date | None, ParsedRow]]:
    rows: list[tuple[date | None, ParsedRow, str | None]] = []
    for el in elements:
        kind = (_attr(el, "type") or "").upper()
        data: dict[str, Any] = {
            "raw": _raw(el),
            **_instrument(el, securities),
            "external_id": _attr(el, "transactionID"),
            "description": (_attr(el, "description") or "")[:300] or None,
        }
        day: date | None = None
        try:
            dt = _attr(el, "dateTime")
            day = _date(dt or _attr(el, "reportDate"))
            data["trade_date"] = day.isoformat()
            exec_order = _time_seconds(dt)
            if exec_order is not None:
                data["execution_order"] = exec_order
            if kind not in _SPLITS:
                raise ValueError(f"IBKR corporate action '{kind or '?'}' isn't supported yet")
            _require_security(data)
            if not data["external_id"]:
                raise ValueError(NO_TRANSACTION_ID)
            if not _attr(el, "actionID"):
                # Without it, a split in several rows can't be told from separate splits.
                raise ValueError("a split without an Action ID (add it to the query)")
            quantity = _decimal(el, "quantity")
            if not quantity:
                raise ValueError("a split without a change in units")
            if _decimal(el, "amount") or _decimal(el, "proceeds"):
                raise ValueError("a split with a cash amount isn't supported yet")
            data.update(
                type=T.SPLIT.value,
                trade_date=day.isoformat(),
                quantity=format_decimal(quantity),
                amount="0",
                currency=_attr(el, "currency") or "GBP",
            )
            rows.append((day, ParsedRow(0, data), _attr(el, "actionID")))
        except ValueError as exc:
            rows.append((day, ParsedRow(0, data, error=str(exc)[:300]), _attr(el, "actionID")))
    # One row per action is a split. Several rows (units removed and reissued, perhaps under a
    # new ISIN) are a conversion, whose book cost needs carrying over: not supported yet.
    per_action = Counter(action for _, _, action in rows if action)
    for _, row, action in rows:
        if action and per_action[action] > 1 and row.error is None:
            row.error = "a split in several rows (units removed and reissued) isn't supported yet"
    return [(day, row) for day, row, _ in rows]
