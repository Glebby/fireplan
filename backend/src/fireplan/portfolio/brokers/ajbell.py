"""AJ Bell "transaction history" CSV export.

Layout (header, then newest-first rows; UTF-8 with a BOM; dd/mm/yyyy dates; unsigned amounts):

    "Date","Transaction","Description","Quantity","Price","Amount (GBP)","Reference"
    "15/03/2024","Sale","Example World ETF GBP","40","£80.502500","3210.05","EX24S1"

- Instruments are identified only by `Description` (no ISIN or ticker), so rows are mapped by name
  and the mapping is remembered (`instrument_symbols.source = 'ajbell'`).
- `Amount` is the cash that moved, dealing charges included; `Price` is an average in pounds.
- `Reference` is unique per row and becomes the transaction's `external_id`.
- `ERI Distribution` rows are notional excess reportable income, not cash: ignored (decision 34).
- The export has trades only; the account's cash isn't tracked until a cash event (ADR 0008).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from fireplan.models import TransactionType
from fireplan.portfolio import ledger
from fireplan.portfolio.importing import (
    REPEATED_HEADER,
    ParsedRow,
    is_repeated_header,
    parse_date,
    parse_decimal,
)
from fireplan.schemas.types import format_decimal

_AMOUNT_HEADER = re.compile(r"^Amount \(([A-Z]{3})\)$")
_REQUIRED = ("Date", "Transaction", "Description", "Quantity", "Price", "Reference")

_TYPES: dict[str, TransactionType] = {
    "purchase": TransactionType.BUY,
    "sale": TransactionType.SELL,
}
_IGNORED: dict[str, str] = {
    "eri distribution": "Excess reportable income is notional, not cash; not imported",
}


def _amount_header(headers: Sequence[str]) -> tuple[str, str] | None:
    for h in headers:
        m = _AMOUNT_HEADER.match(h.strip())
        if m:
            return h, m.group(1)
    return None


def matches(headers: Sequence[str]) -> bool:
    names = {h.strip() for h in headers}
    return all(r in names for r in _REQUIRED) and _amount_header(headers) is not None


def parse(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    preamble: Sequence[Sequence[str]] = (),
) -> list[ParsedRow]:
    amount = _amount_header(headers)
    assert amount is not None, "not an AJ Bell transaction history"
    amount_header, currency = amount
    index = {h: i for i, h in enumerate(headers)}
    out: list[ParsedRow] = []
    for n, cells in enumerate(rows, start=1):

        def cell(header: str, cells: Sequence[str] = cells) -> str:
            i = index[header]
            return cells[i].strip() if i < len(cells) else ""

        raw = {h: (cells[i] if i < len(cells) else "") for h, i in index.items() if h}
        if is_repeated_header(cells, headers):
            out.append(ParsedRow(n, {"raw": raw}, ignored=REPEATED_HEADER))
            continue
        description = cell("Description")
        data: dict[str, Any] = {
            "raw": raw,
            "isin": None,
            "symbol": None,
            "name": description[:200] or None,
            "external_id": cell("Reference")[:100] or None,
            "description": None,
            "currency": currency,
        }
        kind = cell("Transaction")
        try:
            trade_date = parse_date(cell("Date"), "%d/%m/%Y").isoformat()
            data["trade_date"] = trade_date
            reason = _IGNORED.get(kind.lower())
            if reason:
                out.append(ParsedRow(n, data, ignored=reason))
                continue
            tx_type = _TYPES.get(kind.lower())
            if tx_type is None:
                raise ValueError(f"unknown AJ Bell transaction type '{kind}'")
            if not description:
                raise ValueError("no description (instrument)")
            quantity = parse_decimal(cell("Quantity"))
            price = parse_decimal(cell("Price"))
            value = parse_decimal(cell(amount_header))
            if value is None:
                raise ValueError("no amount")
            signed_qty, signed_amount = ledger.normalise_signs(tx_type, quantity, value)
            data.update(
                type=tx_type.value,
                quantity=format_decimal(signed_qty) if signed_qty else None,
                price=format_decimal(abs(price)) if price else None,
                # The Price column is in pounds whatever the line's quote currency.
                price_currency=currency,
                amount=format_decimal(signed_amount),
            )
            out.append(ParsedRow(n, data))
        except ValueError as exc:
            out.append(ParsedRow(n, data, error=str(exc)[:300]))
    return out
