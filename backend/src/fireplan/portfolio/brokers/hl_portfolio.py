"""Hargreaves Lansdown holdings CSV export: a snapshot of positions and cash.

Layout (Windows-1252; the date and cash are in the preamble; a totals line and a note follow):

    HL SIPP, , , ,
    Client Name:,Mr A Example, , ,
    Client Number:, 1234567, , ,
    Spreadsheet created at,20-12-2026 18:00, , ,

    Stock value:,"1,500.00", , ,
    Total cash:,"12.34", , ,
    Amount available to invest:,"10.00", , ,
    Total value:,"1,512.34", , ,

    Code,Stock,Units held,Price (pence),Value (£),Cost (£),Gain/loss (£),Gain/loss (%),
    "EXMP","Example Fund ETF USD(GBP)","100","650.00","650.00","600.00","50.00","8.33"
    "","Totals","","","650.00","600.00","50.00","8.33"
    "Shares are valued at the bid-price, ..."

- `Stock` is the name the transaction history uses, so mappings are shared
  (`instrument_symbols.source = 'hl'`).
- `Code` is the LSE ticker for shares, trusts and ETFs (an identifier, like AJ Bell's
  "LSE:VUSA") and the SEDOL for funds (kept for reference only).
- Cash is "Total cash" (not "Amount available to invest", which nets off money HL holds back).
- Rows normalise to `snapshot = "holding" | "cash"` (see `fireplan.portfolio.snapshot`).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fireplan.portfolio.brokers.hl import value_header
from fireplan.portfolio.importing import (
    REPEATED_HEADER,
    ParsedRow,
    is_repeated_header,
    parse_date,
    parse_decimal,
)
from fireplan.schemas.types import format_decimal

_REQUIRED = ("Code", "Stock", "Units held")
_PRICE_HEADER = re.compile(r"^Price \((?P<unit>[^)]+)\)$")
_SEDOL = re.compile(r"^[0-9BCDFGHJKLMNPQRSTVWXYZ]{6}[0-9]$")
_SEDOL_WEIGHTS = (1, 3, 1, 7, 3, 9, 1)
_DATE_FORMATS = ("%d-%m-%Y", "%d/%m/%Y")


def is_sedol(code: str) -> bool:
    """A SEDOL with a valid check digit (fund codes), as opposed to an exchange ticker."""
    if not _SEDOL.match(code):
        return False
    values = [int(c, 36) for c in code]
    total = sum(v * w for v, w in zip(values[:6], _SEDOL_WEIGHTS, strict=False))
    return (10 - total % 10) % 10 == values[6]


def _price_header(headers: Sequence[str]) -> tuple[str, str] | None:
    """(the "Price (pence)" header, the price's currency)."""
    for h in headers:
        m = _PRICE_HEADER.match(h.strip())
        if m:
            unit = m.group("unit").strip().lower()
            if unit in ("pence", "p"):
                return h, "GBX"
            if unit in ("£", "gbp", "pounds"):
                return h, "GBP"
    return None


def matches(headers: Sequence[str]) -> bool:
    names = {h.strip() for h in headers}
    return (
        all(r in names for r in _REQUIRED)
        and _price_header(headers) is not None
        and value_header(headers) is not None
    )


def _preamble_value(preamble: Sequence[Sequence[str]], label: str) -> str | None:
    for line in preamble:
        if line and line[0].strip().rstrip(":").strip().lower() == label:
            return line[1].strip() if len(line) > 1 else None
    return None


def _date(text: str) -> str:
    for fmt in _DATE_FORMATS:
        try:
            return parse_date(text, fmt).isoformat()
        except ValueError:
            continue
    raise ValueError(f"'{text.strip()}' is not a date")


def parse(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    preamble: Sequence[Sequence[str]] = (),
) -> list[ParsedRow]:
    price = _price_header(headers)
    value = value_header(headers)
    assert price is not None and value is not None, "not an HL holdings export"
    price_col, price_currency = price
    value_col, currency = value
    cost_col = next((h for h in headers if h.strip().startswith("Cost (")), None)
    index = {h: i for i, h in enumerate(headers)}
    created = _preamble_value(preamble, "spreadsheet created at")
    try:
        on: str | None = _date(created) if created else None
        date_error = None if on else "the file has no date ('Spreadsheet created at')"
    except ValueError as exc:
        on, date_error = None, str(exc)

    out: list[ParsedRow] = []
    for n, cells in enumerate(rows, start=1):

        def cell(header: str | None, cells: Sequence[str] = cells) -> str:
            if header is None or header not in index:
                return ""
            i = index[header]
            return cells[i].strip() if i < len(cells) else ""

        raw = {h: (cells[i] if i < len(cells) else "") for h, i in index.items() if h}
        if is_repeated_header(cells, headers):
            out.append(ParsedRow(n, {"raw": raw}, ignored=REPEATED_HEADER))
            continue
        code, stock, units = cell("Code"), cell("Stock"), cell("Units held")
        data: dict[str, Any] = {
            "raw": raw,
            "isin": None,
            "symbol": None,
            "external_id": None,
            "description": None,
        }
        if not units and (not code or not stock):
            # The totals line has no code; the closing note is a single cell.
            reason = "Totals line" if stock.lower() == "totals" else "Not a holding (a note)"
            out.append(ParsedRow(n, data, ignored=reason))
            continue
        try:
            if date_error:
                raise ValueError(date_error)
            data["trade_date"] = on
            if not stock:
                raise ValueError("no investment name")
            quantity = parse_decimal(units)
            if quantity is None:
                raise ValueError("no units")
            unit_price = parse_decimal(cell(price_col))
            worth = parse_decimal(cell(value_col))
            cost = parse_decimal(cell(cost_col))
            sedol = code.upper() if is_sedol(code.upper()) else None
            ticker = code.upper()[:20] if code and not sedol else None
            data.update(
                snapshot="holding",
                name=stock[:200],
                ticker=ticker,
                exchange="LSE" if ticker else None,
                sedol=sedol,
                quantity=format_decimal(quantity),
                price=format_decimal(abs(unit_price)) if unit_price else None,
                price_currency=price_currency,
                currency=currency,
                value=format_decimal(worth) if worth is not None else None,
                book_cost=format_decimal(cost) if cost is not None and cost >= 0 else None,
            )
            out.append(ParsedRow(n, data))
        except ValueError as exc:
            out.append(ParsedRow(n, data, error=str(exc)[:300]))

    # The cash balance is in the preamble; it becomes a row of its own after the holdings.
    total_cash = _preamble_value(preamble, "total cash")
    if total_cash is not None:
        data = {
            "raw": {"Total cash": total_cash},
            "isin": None,
            "symbol": None,
            "external_id": None,
            "description": None,
            "snapshot": "cash",
            "name": None,
            "currency": currency,
        }
        try:
            if date_error:
                raise ValueError(date_error)
            data["trade_date"] = on
            amount = parse_decimal(total_cash)
            if amount is None:
                raise ValueError("no cash amount")
            data["amount"] = format_decimal(amount)
            out.append(ParsedRow(len(rows) + 1, data))
        except ValueError as exc:
            out.append(ParsedRow(len(rows) + 1, data, error=str(exc)[:300]))
    return out
