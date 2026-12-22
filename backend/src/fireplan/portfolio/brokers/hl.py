"""Hargreaves Lansdown transaction-history CSV export.

Layout (Windows-1252; preamble lines with client details; dd/mm/yyyy; newest first; signed values):

    Portfolio Summary
    Client Name:,Mr A Example
    Client Number:,1234567
    Valuation as at,20-12-2026 18:00

    Trade date,Settle date,Reference,Description,Unit cost (p),Quantity,Value (£)
    "10/12/2026","12/12/2026","B123","Example Fund Class B - Accumulation (GBP) 1.5 @  150.000000",
        "150.000000","1.500000","-2.25"
    "09/12/2026","09/12/2026","INTEREST","Interest From 10/11/2026 TO 09/12/2026","n/a","n/a","0.08"

- Trades say what was dealt only in the description: "<name> <quantity> @ <price in pence>",
  sometimes with a note ("<name> Fee Sale - <quantity> @ <price>"). The value's sign tells a buy
  from a sale; it includes dealing charges.
- Cash rows are recognised by their reference and description: contributions (deposits), pension
  transfers in, the platform fee, interest, and dividends (`Income Re-Investment <payer>`) and
  fund loyalty bonuses (`Unit Rebate Re-Investment <payer>`). Any other row is an error until a
  sample shows what it means.
- Dividend payers are short or truncated names ("Vanguard Funds Plc"). A payer is linked to the
  one instrument name in the same file that starts with its words; otherwise it stays a name of its
  own to map (ADR 0008).
- Only trade references are unique ("B…", "S…"); they become `external_id`. Fee, interest and
  contribution rows repeat theirs ("MANAGE FEE", "INTEREST"), so they dedupe by content.
- Instruments have no ISIN or ticker here: names are mapped and remembered
  (`instrument_symbols.source = 'hl'`), shared with the holdings export.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from fireplan.models import TransactionType
from fireplan.portfolio.importing import (
    REPEATED_HEADER,
    ParsedRow,
    is_repeated_header,
    parse_date,
    parse_decimal,
)
from fireplan.schemas.types import format_decimal

_REQUIRED = ("Trade date", "Reference", "Description", "Unit cost (p)", "Quantity")
_VALUE_HEADER = re.compile(r"^Value \((?P<currency>.+)\)$")
_CURRENCY_SIGNS = {"£": "GBP", "$": "USD", "€": "EUR"}

# "<name> [<note> - ]<quantity> @ <price>"; the name is the shortest prefix that fits.
_TRADE = re.compile(
    r"^(?P<name>.+?)\s+(?:(?P<note>[A-Za-z][A-Za-z ]*?)\s*-\s*)?"
    r"(?P<quantity>\d[\d,]*(?:\.\d+)?|\.\d+)\s+@\s+(?P<price>[\d,]*\.?\d+)\s*$"
)
_DIVIDENDS = ("income re-investment", "unit rebate re-investment")
_SHARE_CLASS_WORDS = ("accumulation", "income", "acc", "inc", "dist")


def value_header(headers: Sequence[str]) -> tuple[str, str] | None:
    """(the "Value (£)" header, its currency)."""
    for h in headers:
        m = _VALUE_HEADER.match(h.strip())
        if m:
            sign = m.group("currency").strip()
            currency = _CURRENCY_SIGNS.get(sign) or (sign.upper() if len(sign) == 3 else None)
            if currency:
                return h, currency
    return None


def matches(headers: Sequence[str]) -> bool:
    names = {h.strip() for h in headers}
    return all(r in names for r in _REQUIRED) and value_header(headers) is not None


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9&]+", text.lower())


def _payer_words(payer: str) -> list[str]:
    """The payer's words without trailing share-class marks, even truncated ones ("(Ac")."""
    words = _words(payer)
    while len(words) > 2 and any(w.startswith(words[-1]) for w in _SHARE_CLASS_WORDS):
        words.pop()
    return words


def link_payer(payer: str, names: Iterable[str]) -> str | None:
    """The one name among `names` that starts with the payer's words (the last of which may be
    cut short), or None when there are none or several."""
    wanted = _payer_words(payer)
    if not wanted:
        return None
    found = set()
    for name in names:
        words = _words(name)
        if len(words) < len(wanted):
            continue
        if words[: len(wanted) - 1] == wanted[:-1] and words[len(wanted) - 1].startswith(
            wanted[-1]
        ):
            found.add(name)
    return found.pop() if len(found) == 1 else None


def _kind(reference: str, description: str) -> TransactionType | None:
    """The type of a row without units, from its reference and description."""
    ref, text = reference.strip().upper(), description.strip().lower()
    if text.startswith(_DIVIDENDS):
        return TransactionType.DIVIDEND
    if ref == "MANAGE FEE":
        return TransactionType.FEE
    if ref == "INTEREST" or text.startswith("interest"):
        return TransactionType.INTEREST
    if "contribution" in text:
        return TransactionType.DEPOSIT
    if text.startswith("sipp transfer"):
        return TransactionType.TRANSFER_IN
    return None


def parse(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    preamble: Sequence[Sequence[str]] = (),
) -> list[ParsedRow]:
    value = value_header(headers)
    assert value is not None, "not an HL transaction history"
    value_col, currency = value
    index = {h: i for i, h in enumerate(headers)}
    out: list[ParsedRow] = []
    payers: list[tuple[ParsedRow, str]] = []
    for n, cells in enumerate(rows, start=1):

        def cell(header: str, cells: Sequence[str] = cells) -> str:
            i = index[header]
            return cells[i].strip() if i < len(cells) else ""

        raw = {h: (cells[i] if i < len(cells) else "") for h, i in index.items() if h}
        if is_repeated_header(cells, headers):
            out.append(ParsedRow(n, {"raw": raw}, ignored=REPEATED_HEADER))
            continue
        reference, description = cell("Reference"), cell("Description")
        data: dict[str, Any] = {
            "raw": raw,
            "isin": None,
            "symbol": None,
            "name": None,
            "external_id": None,
            "description": description[:300] or None,
            "currency": currency,
        }
        row = ParsedRow(n, data)
        out.append(row)
        try:
            data["trade_date"] = parse_date(cell("Trade date"), "%d/%m/%Y").isoformat()
            amount = parse_decimal(cell(value_col))
            if amount is None:
                raise ValueError("no value")
            quantity = parse_decimal(cell("Quantity"))
            if quantity is not None:
                trade = _TRADE.match(description)
                if trade is None:
                    raise ValueError(f"can't read the investment from '{description[:200]}'")
                if amount == 0:
                    raise ValueError(f"unknown HL transaction '{description[:200]}'")
                buy = amount < 0
                price = parse_decimal(cell("Unit cost (p)"))
                data.update(
                    type=(TransactionType.BUY if buy else TransactionType.SELL).value,
                    name=trade.group("name")[:200],
                    # Deal references are unique per trade.
                    external_id=reference[:100] or None,
                    description=None,
                    quantity=format_decimal(abs(quantity) if buy else -abs(quantity)),
                    price=format_decimal(abs(price)) if price else None,
                    price_currency="GBX",  # "Unit cost (p)"
                    amount=format_decimal(amount),
                )
                continue
            tx_type = _kind(reference, description)
            if tx_type is None:
                raise ValueError(f"unknown HL transaction '{description[:200]}'")
            # Signed as in the file: a wrong sign shows up as an error rather than being flipped.
            data.update(
                type=tx_type.value, quantity=None, price=None, amount=format_decimal(amount)
            )
            if tx_type is TransactionType.DIVIDEND:
                lower = description.lower()
                prefix = next(p for p in _DIVIDENDS if lower.startswith(p))
                payer = description[len(prefix) :].strip()
                if not payer:
                    raise ValueError("no payer for the dividend")
                payers.append((row, payer))
        except ValueError as exc:
            row.error = str(exc)[:300]

    # Link each dividend to the investment it came from, by the names traded in this file.
    traded = {r.data["name"] for r in out if r.data.get("name") and r.error is None}
    for row, payer in payers:
        row.data["name"] = (link_payer(payer, traded) or payer)[:200]
    return out
