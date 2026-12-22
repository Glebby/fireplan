"""AJ Bell "portfolio" (holdings valuation) CSV export: a snapshot of positions and cash.

Layout (Windows-1252, "£" in headers; one row per holding plus a cash line):

    "Investment","Quantity","Price","Value (£)","Cost (£)","Change (£)","Change (%)",
    "Price +/- today (%)","Valuation currency","Market currency","Exchange rate","Date","Time",
    "Portfolio","Ticker"
    "Example Fund ETF USD Acc GBP (LSE:EXMP)","100","6.50","650.00","600.00",...,"GBP","GBP","1",
    "20-Dec-26","18:00","ISA","EXMP"
    "Cash GBP","-12.34","1","-12.34","-12.34",...,"GBP","GBP","1","20-Dec-26","18:00","ISA"

- `Investment` is the transaction-history description plus " (EXCHANGE:TICKER)", so name
  mappings are shared with the transaction import (`instrument_symbols.source = 'ajbell'`).
- `Price` is in the market currency; `Value` and `Cost` in the valuation currency.
- Rows normalise to `snapshot = "holding" | "cash"`; reconciling them against the ledger happens
  in `fireplan.portfolio.snapshot`.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fireplan.portfolio.importing import (
    REPEATED_HEADER,
    ParsedRow,
    is_repeated_header,
    parse_date,
    parse_decimal,
)
from fireplan.schemas.types import format_decimal

_REQUIRED = ("Investment", "Quantity", "Price", "Valuation currency", "Market currency", "Date")
_SUFFIX = re.compile(r"^(?P<name>.*?)\s*\((?P<exchange>[A-Z]+):(?P<ticker>[A-Z0-9.]+)\)\s*$")
_CASH = re.compile(r"^Cash\s+(?P<currency>[A-Z]{3})$", re.IGNORECASE)
_DATE_FORMATS = ("%d-%b-%y", "%d-%b-%Y", "%d/%m/%Y", "%Y-%m-%d")


def _currency(text: str) -> str | None:
    t = text.strip()
    if t in ("GBp", "GBX", "GBx"):
        return "GBX"
    return t.upper() if re.fullmatch(r"[A-Za-z]{3}", t) else None


def _value_header(headers: Sequence[str], prefix: str) -> str | None:
    return next((h for h in headers if h.strip().startswith(f"{prefix} (")), None)


def matches(headers: Sequence[str]) -> bool:
    names = {h.strip() for h in headers}
    return all(r in names for r in _REQUIRED) and _value_header(headers, "Value") is not None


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
    index = {h: i for i, h in enumerate(headers)}
    value_header = _value_header(headers, "Value")
    cost_header = _value_header(headers, "Cost")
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
        investment = cell("Investment")
        data: dict[str, Any] = {
            "raw": raw,
            "isin": None,
            "symbol": None,
            "external_id": None,
            "description": None,
        }
        try:
            data["trade_date"] = _date(cell("Date"))
            valuation = _currency(cell("Valuation currency")) or "GBP"
            quantity = parse_decimal(cell("Quantity"))
            if quantity is None:
                raise ValueError("no quantity")
            cash = _CASH.match(investment)
            if cash:
                data.update(
                    snapshot="cash",
                    name=None,
                    currency=cash.group("currency").upper(),
                    amount=format_decimal(quantity),
                )
                out.append(ParsedRow(n, data))
                continue
            if not investment:
                raise ValueError("no investment name")
            suffix = _SUFFIX.match(investment)
            name = suffix.group("name") if suffix else investment
            ticker = cell("Ticker") or (suffix.group("ticker") if suffix else "")
            price = parse_decimal(cell("Price"))
            value = parse_decimal(cell(value_header))
            cost = parse_decimal(cell(cost_header))
            data.update(
                snapshot="holding",
                name=name[:200],
                ticker=ticker.upper()[:20] or None,
                exchange=suffix.group("exchange") if suffix else None,
                quantity=format_decimal(quantity),
                price=format_decimal(abs(price)) if price else None,
                price_currency=_currency(cell("Market currency")),
                currency=valuation,
                value=format_decimal(value) if value is not None else None,
                book_cost=format_decimal(cost) if cost is not None and cost >= 0 else None,
            )
            out.append(ParsedRow(n, data))
        except ValueError as exc:
            out.append(ParsedRow(n, data, error=str(exc)[:300]))
    return out
