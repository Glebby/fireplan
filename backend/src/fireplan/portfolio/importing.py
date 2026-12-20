"""Generic CSV import: parse -> stage rows -> resolve (instruments, validity, duplicates).

Parsing is pure. Resolution reads the household's instruments and the account's existing
transactions. Broker-specific parsers (M4) produce the same normalised row data.
"""

from __future__ import annotations

import csv
import enum
import io
import re
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fireplan.models import ImportRowStatus, Instrument, TransactionType
from fireplan.portfolio import ledger
from fireplan.schemas.types import format_decimal

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20_000
SOURCE_GENERIC_CSV = "generic_csv"


class ImportField(enum.StrEnum):
    DATE = "date"
    TYPE = "type"
    ISIN = "isin"
    SYMBOL = "symbol"
    NAME = "name"
    QUANTITY = "quantity"
    PRICE = "price"
    AMOUNT = "amount"
    CURRENCY = "currency"
    EXTERNAL_ID = "external_id"
    DESCRIPTION = "description"


REQUIRED_FIELDS = (ImportField.DATE, ImportField.TYPE, ImportField.AMOUNT)

# Header aliases (compared lower-case with spaces, underscores and dashes removed).
_ALIASES: dict[ImportField, tuple[str, ...]] = {
    ImportField.DATE: (
        "date",
        "tradedate",
        "transactiondate",
        "dealdate",
        "settlementdate",
        "valuedate",
    ),
    ImportField.TYPE: ("type", "transactiontype", "action", "activity", "kind"),
    ImportField.ISIN: ("isin",),
    ImportField.SYMBOL: ("symbol", "ticker", "epic", "code", "sedol", "tidm"),
    ImportField.NAME: (
        "name",
        "security",
        "instrument",
        "stock",
        "investment",
        "fund",
        "securityname",
        "stockname",
    ),
    ImportField.QUANTITY: ("quantity", "qty", "units", "shares", "unitsquantity"),
    ImportField.PRICE: ("price", "unitprice", "priceperunit", "dealprice"),
    ImportField.AMOUNT: (
        "amount",
        "value",
        "netamount",
        "total",
        "consideration",
        "cash",
        "netvalue",
        "totalamount",
    ),
    ImportField.CURRENCY: ("currency", "ccy", "settlementcurrency"),
    ImportField.EXTERNAL_ID: ("id", "transactionid", "reference", "ref", "tradeid", "externalid"),
    ImportField.DESCRIPTION: ("description", "details", "narrative", "memo", "notes", "comment"),
}

_TYPE_ALIASES: dict[str, TransactionType] = {
    alias: t
    for t, aliases in {
        TransactionType.BUY: ("buy", "bought", "purchase", "b"),
        TransactionType.SELL: ("sell", "sold", "sale", "s"),
        TransactionType.DIVIDEND: ("dividend", "div", "distribution", "dividendpayment"),
        TransactionType.INTEREST: ("interest", "interestpaid", "creditinterest"),
        TransactionType.FEE: (
            "fee",
            "fees",
            "charge",
            "commission",
            "platformfee",
            "managementfee",
            "custodyfee",
            "tax",
            "stampduty",
        ),
        TransactionType.DEPOSIT: (
            "deposit",
            "contribution",
            "subscription",
            "cashin",
            "paymentin",
            "topup",
            "lumpsum",
        ),
        TransactionType.WITHDRAWAL: (
            "withdrawal",
            "withdraw",
            "cashout",
            "paymentout",
            "redemption",
        ),
        TransactionType.FX: ("fx", "conversion", "currencyexchange", "currencyconversion", "forex"),
        TransactionType.TRANSFER_IN: ("transferin", "transfer_in", "stocktransferin"),
        TransactionType.TRANSFER_OUT: ("transferout", "transfer_out", "stocktransferout"),
        TransactionType.OPENING_POSITION: ("opening", "openingposition", "openingbalance"),
        TransactionType.SPLIT: ("split", "consolidation", "stocksplit"),
    }.items()
    for alias in aliases
}

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%d-%b-%Y",
    "%Y%m%d",
    "%m/%d/%Y",
    "%Y/%m/%d",
)


class ImportFileError(ValueError):
    """The file can't be parsed at all (encoding, no header, too big)."""


def _norm(text: str) -> str:
    return re.sub(r"[\s_\-./]", "", text.strip().lower())


def decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportFileError("The file isn't text (UTF-8 or Windows-1252)")


def read_table(raw: bytes) -> tuple[list[str], list[list[str]]]:
    if len(raw) > MAX_BYTES:
        raise ImportFileError("The file is larger than 5 MB")
    text = decode(raw)
    sample = text[:8192]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ImportFileError("The file needs a header row and at least one data row")
    if len(rows) - 1 > MAX_ROWS:
        raise ImportFileError(f"The file has more than {MAX_ROWS} rows")
    headers = [h.strip() for h in rows[0]]
    return headers, rows[1:]


def detect_mapping(headers: Sequence[str]) -> dict[ImportField, str]:
    """Best-guess column for each field from common header names."""
    normalised = {_norm(h): h for h in headers if h}
    mapping: dict[ImportField, str] = {}
    used: set[str] = set()
    for field_, aliases in _ALIASES.items():
        for alias in aliases:
            header = normalised.get(alias)
            if header and header not in used:
                mapping[field_] = header
                used.add(header)
                break
    return mapping


def parse_decimal(text: str | None) -> Decimal | None:
    """'£1,234.50' -> 1234.50; '(12.30)' -> -12.30; '' -> None."""
    if text is None:
        return None
    s = text.strip()
    if not s or s in {"-", "--", "n/a", "N/A"}:
        return None
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"[£$€\s,]|GBP|USD|EUR|GBX|p$", "", s, flags=re.IGNORECASE)
    if s.endswith("-"):  # trailing minus
        negative, s = True, s[:-1]
    try:
        value = Decimal(s)
    except InvalidOperation as exc:
        raise ValueError(f"'{text.strip()}' is not a number") from exc
    if not value.is_finite():
        raise ValueError(f"'{text.strip()}' is not a number")
    value = -value if negative else value
    return value.quantize(Decimal("0.000001"))


def parse_date(text: str, fmt: str | None) -> date:
    s = text.strip()
    s = s.split("T")[0] if re.match(r"^\d{4}-\d{2}-\d{2}T", s) else s
    s = re.sub(r"\s+\d{1,2}:\d{2}(:\d{2})?$", "", s)  # drop a trailing time
    formats = (fmt,) if fmt else DATE_FORMATS
    for f in formats:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise ValueError(f"'{text.strip()}' is not a date" + (f" in format {fmt}" if fmt else ""))


def parse_type(text: str) -> TransactionType:
    t = _TYPE_ALIASES.get(_norm(text)) or _TYPE_ALIASES.get(text.strip().lower())
    if t is None:
        raise ValueError(f"unknown transaction type '{text.strip()}'")
    return t


@dataclass
class ParsedRow:
    row_number: int  # 1-based data row (header excluded)
    data: dict[str, Any]
    error: str | None = None


def parse_rows(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    mapping: dict[ImportField, str],
    *,
    date_format: str | None,
    default_currency: str,
) -> list[ParsedRow]:
    index = {h: i for i, h in enumerate(headers)}
    out: list[ParsedRow] = []
    for n, cells in enumerate(rows, start=1):

        def cell(f: ImportField, cells: Sequence[str] = cells) -> str | None:
            header = mapping.get(f)
            if header is None or header not in index or index[header] >= len(cells):
                return None
            value = cells[index[header]].strip()
            return value or None

        data: dict[str, Any] = {
            "raw": {h: (cells[i] if i < len(cells) else "") for h, i in index.items() if h},
            "isin": (cell(ImportField.ISIN) or "").upper() or None,
            "symbol": cell(ImportField.SYMBOL),
            "name": cell(ImportField.NAME),
            "external_id": cell(ImportField.EXTERNAL_ID),
            "description": (cell(ImportField.DESCRIPTION) or "")[:300] or None,
        }
        try:
            raw_date, raw_type = cell(ImportField.DATE), cell(ImportField.TYPE)
            if not raw_date:
                raise ValueError("no date")
            if not raw_type:
                raise ValueError("no transaction type")
            tx_type = parse_type(raw_type)
            amount = parse_decimal(cell(ImportField.AMOUNT)) or Decimal(0)
            quantity = parse_decimal(cell(ImportField.QUANTITY))
            price = parse_decimal(cell(ImportField.PRICE))
            quantity, amount = ledger.normalise_signs(tx_type, quantity, amount)
            currency = (cell(ImportField.CURRENCY) or default_currency).upper()
            if currency == "GBP" and (cell(ImportField.CURRENCY) or "") == "GBp":
                currency = "GBX"
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise ValueError(f"'{currency}' is not a currency code")
            data.update(
                type=tx_type.value,
                trade_date=parse_date(raw_date, date_format).isoformat(),
                quantity=format_decimal(quantity) if quantity else None,
                price=format_decimal(abs(price)) if price else None,
                amount=format_decimal(amount),
                currency=currency,
            )
            out.append(ParsedRow(n, data))
        except ValueError as exc:
            out.append(ParsedRow(n, data, error=str(exc)[:300]))
    return out


# --- resolution ---------------------------------------------------------------------------

_INSTRUMENT_TYPES = {
    TransactionType.BUY,
    TransactionType.SELL,
    TransactionType.SPLIT,
    TransactionType.DIVIDEND,
    TransactionType.FEE,
}
_UNIT_OR_CASH_TYPES = {
    TransactionType.TRANSFER_IN,
    TransactionType.TRANSFER_OUT,
    TransactionType.OPENING_POSITION,
}


def instrument_key(data: dict[str, Any]) -> str | None:
    """The identifier shown to the user for mapping: ISIN when present, else the symbol."""
    return data.get("isin") or data.get("symbol")


@dataclass
class Resolution:
    status: ImportRowStatus
    message: str | None = None
    instrument_id: uuid.UUID | None = None
    dedupe_hash: str | None = None


@dataclass
class InstrumentIndex:
    by_isin: dict[str, list[Instrument]] = field(default_factory=dict)
    by_csv_symbol: dict[str, uuid.UUID] = field(default_factory=dict)

    @classmethod
    def build(
        cls, instruments: Sequence[Instrument], csv_symbols: dict[str, uuid.UUID]
    ) -> InstrumentIndex:
        index = cls(by_csv_symbol=dict(csv_symbols))
        for inst in instruments:
            if inst.isin:
                index.by_isin.setdefault(inst.isin, []).append(inst)
        return index

    def find(self, data: dict[str, Any]) -> uuid.UUID | None:
        for key in (data.get("symbol"), data.get("isin")):
            if key and key in self.by_csv_symbol:
                return self.by_csv_symbol[key]
        isin = data.get("isin")
        if isin and isin in self.by_isin:
            candidates = self.by_isin[isin]
            # Prefer the line in the row's currency, then sterling lines.
            ranked = sorted(
                candidates,
                key=lambda i: (
                    i.currency != data.get("currency"),
                    i.currency not in ("GBP", "GBX"),
                ),
            )
            return ranked[0].id
        return None


def resolve(
    parsed: Sequence[tuple[dict[str, Any], str | None]],
    *,
    account_id: uuid.UUID,
    index: InstrumentIndex,
    existing_hashes: dict[str, int],
    existing_external_ids: set[str],
) -> list[Resolution]:
    """Status for each (data, parse_error) row, in order."""
    out: list[Resolution] = []
    seen_hashes: Counter[str] = Counter()
    seen_ids: set[str] = set()
    for data, parse_error in parsed:
        if parse_error:
            out.append(Resolution(ImportRowStatus.ERROR, parse_error))
            continue
        tx_type = TransactionType(data["type"])
        quantity = Decimal(data["quantity"]) if data.get("quantity") else None
        amount = Decimal(data["amount"])
        key = instrument_key(data)
        # Transfers and opening positions are of units only when they have a quantity.
        wants_instrument = key is not None and (
            tx_type in _INSTRUMENT_TYPES
            or (tx_type in _UNIT_OR_CASH_TYPES and quantity is not None)
        )
        instrument_id = index.find(data) if wants_instrument else None
        if wants_instrument and instrument_id is None:
            out.append(Resolution(ImportRowStatus.UNMAPPED, f"Unknown instrument {key}"))
            continue
        error = ledger.validate(ledger.LedgerEntry(tx_type, instrument_id, quantity, amount))
        if error:
            out.append(Resolution(ImportRowStatus.ERROR, error))
            continue

        digest = ledger.dedupe_hash(
            account_id=account_id,
            trade_date=date.fromisoformat(data["trade_date"]),
            tx_type=tx_type,
            instrument_id=instrument_id,
            quantity=quantity,
            amount=amount,
            currency=data["currency"],
        )
        external_id = data.get("external_id")
        if external_id and (external_id in existing_external_ids or external_id in seen_ids):
            out.append(
                Resolution(
                    ImportRowStatus.DUPLICATE, "Already imported (same ID)", instrument_id, digest
                )
            )
            continue
        # The n-th identical row is a duplicate if the account already has n such rows.
        occurrence = seen_hashes[digest]
        seen_hashes[digest] += 1
        if not external_id and occurrence < existing_hashes.get(digest, 0):
            out.append(
                Resolution(
                    ImportRowStatus.DUPLICATE, "Already in the ledger", instrument_id, digest
                )
            )
            continue
        if external_id:
            seen_ids.add(external_id)
        out.append(Resolution(ImportRowStatus.NEW, None, instrument_id, digest))
    return out
