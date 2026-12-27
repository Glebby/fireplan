"""CSV import: parse -> stage rows -> resolve (instruments, validity, duplicates).

Parsing is pure. Resolution reads the household's instruments and the account's existing
transactions. Broker-specific parsers (`fireplan.portfolio.brokers`) produce the same normalised
row data as the generic parser here.
"""

from __future__ import annotations

import csv
import enum
import io
import re
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fireplan.models import ImportRowStatus, Instrument, SymbolSource, TransactionType
from fireplan.portfolio import ledger
from fireplan.schemas.types import format_decimal

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 20_000
MAX_ABS_VALUE = Decimal(10) ** 14  # amounts, quantities and prices are NUMERIC(20,6)


class ImportSource(enum.StrEnum):
    """File format of an import. Stored on the batch; broker formats are auto-detected."""

    GENERIC_CSV = "generic_csv"
    AJBELL = "ajbell"
    AJBELL_PORTFOLIO = "ajbell_portfolio"
    HL = "hl"
    HL_PORTFOLIO = "hl_portfolio"
    IBKR = "ibkr"  # Flex Query XML (not a table: see `brokers.ibkr`)


SOURCE_GENERIC_CSV = ImportSource.GENERIC_CSV.value

# Holdings snapshots (positions + cash on a date) rather than transactions: committing one
# reconciles the account to it (ADR 0008).
SNAPSHOT_SOURCES = frozenset({ImportSource.AJBELL_PORTFOLIO, ImportSource.HL_PORTFOLIO})

# Where remembered instrument mappings for each source live (`instrument_symbols.source`).
# A broker's transaction and holdings exports share one namespace: they use the same names.
MAPPING_SOURCE: dict[ImportSource, SymbolSource] = {
    ImportSource.GENERIC_CSV: SymbolSource.CSV,
    ImportSource.AJBELL: SymbolSource.AJBELL,
    ImportSource.AJBELL_PORTFOLIO: SymbolSource.AJBELL,
    ImportSource.HL: SymbolSource.HL,
    ImportSource.HL_PORTFOLIO: SymbolSource.HL,
    ImportSource.IBKR: SymbolSource.IBKR,
}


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
        TransactionType.CASH_ADJUSTMENT: ("cashadjustment", "balanceadjustment"),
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


def read_rows(raw: bytes) -> list[list[str]]:
    """The file's non-blank rows (header and any preamble lines included)."""
    if len(raw) > MAX_BYTES:
        raise ImportFileError("The file is larger than 5 MB")
    text = decode(raw)
    sample = text[:8192]
    try:
        dialect: Any = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) - 1 > MAX_ROWS:
        raise ImportFileError(f"The file has more than {MAX_ROWS} rows")
    return rows


def split_table(
    rows: Sequence[Sequence[str]], header_at: int = 0
) -> tuple[list[list[str]], list[str], list[list[str]]]:
    """(preamble lines, header, data rows) with the header on row `header_at`."""
    if len(rows) - header_at < 2:
        raise ImportFileError("The file needs a header row and at least one data row")
    headers = [h.strip() for h in rows[header_at]]
    return [list(r) for r in rows[:header_at]], headers, [list(r) for r in rows[header_at + 1 :]]


def read_table(raw: bytes) -> tuple[list[str], list[list[str]]]:
    """Header (the first row) and data rows. Broker exports with preamble lines before the
    header are read with `fireplan.portfolio.brokers.read_table`."""
    _, headers, rows = split_table(read_rows(raw))
    return headers, rows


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
    # Stored as NUMERIC(20,6): at most 14 digits before the point.
    if abs(value) >= MAX_ABS_VALUE:
        raise ValueError(f"'{text.strip()}' is too large")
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
    ignored: str | None = None  # why a recognised row is never imported


REPEATED_HEADER = "Repeated header line (files joined together?); skipped"


def is_repeated_header(cells: Sequence[str], headers: Sequence[str]) -> bool:
    """A copy of the header inside the data, e.g. when two exports are pasted together."""
    named = [h for h in headers if h]
    stripped = [c.strip().lstrip("\ufeff").strip() for c in cells[: len(headers)]]
    return bool(named) and [s for s in stripped if s] == named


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

        raw = {h: (cells[i] if i < len(cells) else "") for h, i in index.items() if h}
        if is_repeated_header(cells, headers):
            out.append(ParsedRow(n, {"raw": raw}, ignored=REPEATED_HEADER))
            continue
        data: dict[str, Any] = {
            "raw": raw,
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
    """The identifier shown to the user for mapping: the listing when the broker gives one
    (IBKR: lines sharing an ISIN are separate instruments), else the ISIN, else the symbol,
    else the name (some brokers, e.g. AJ Bell, give only a description)."""
    return data.get("listing") or data.get("isin") or data.get("symbol") or data.get("name")


@dataclass(frozen=True)
class PlannedTx:
    """A transaction committing an import row will add (shared by the preview's effect and the
    commit, so both see the same thing)."""

    type: TransactionType
    trade_date: date
    instrument_id: uuid.UUID | None
    quantity: Decimal | None
    amount: Decimal
    currency: str
    price: Decimal | None = None
    book_cost: Decimal | None = None
    description: str | None = None
    external_id: str | None = None
    # Rows with the same link become linked transactions (the two legs of a currency trade).
    link: str | None = None

    def dedupe_hash(self, account_id: uuid.UUID) -> str:
        return ledger.dedupe_hash(
            account_id=account_id,
            trade_date=self.trade_date,
            tx_type=self.type,
            instrument_id=self.instrument_id,
            quantity=self.quantity,
            amount=self.amount,
            currency=self.currency,
        )


@dataclass
class Resolution:
    status: ImportRowStatus
    message: str | None = None
    instrument_id: uuid.UUID | None = None
    dedupe_hash: str | None = None


def yahoo_symbol(ticker: str | None, exchange: str | None) -> str | None:
    """Yahoo symbol for a broker's exchange:ticker pair (only the LSE for now)."""
    if ticker and exchange == "LSE":
        return f"{ticker}.L"
    return None


@dataclass
class InstrumentIndex:
    by_isin: dict[str, list[Instrument]] = field(default_factory=dict)
    # Remembered mappings (symbol, ISIN or name -> instrument) for the import's source.
    by_mapping: dict[str, uuid.UUID] = field(default_factory=dict)
    by_yahoo: dict[str, uuid.UUID] = field(default_factory=dict)
    isin_of: dict[uuid.UUID, str] = field(default_factory=dict)

    @classmethod
    def build(
        cls, instruments: Sequence[Instrument], mappings: dict[str, uuid.UUID]
    ) -> InstrumentIndex:
        index = cls(by_mapping=dict(mappings))
        for inst in instruments:
            if inst.isin:
                index.by_isin.setdefault(inst.isin, []).append(inst)
                index.isin_of[inst.id] = inst.isin
            yahoo = inst.symbol_for(SymbolSource.YAHOO)
            if yahoo:
                index.by_yahoo.setdefault(yahoo.upper(), inst.id)
        return index

    def find(self, data: dict[str, Any]) -> uuid.UUID | None:
        isin: str | None = data.get("isin")

        def fits(found: uuid.UUID) -> bool:
            """A ticker or name match must not contradict the row's ISIN: tickers get reused,
            and an instrument with that exact ISIN beats one without an ISIN."""
            if not isin:
                return True
            known = self.isin_of.get(found)
            if known is not None:
                return known == isin
            return isin not in self.by_isin

        def mapped(key: str | None) -> uuid.UUID | None:
            if key and key in self.by_mapping:
                found = self.by_mapping[key]
                if key == isin or fits(found):
                    return found
            return None

        # An exchange ticker (e.g. AJ Bell's "LSE:VUSA") is an identifier, like an ISIN.
        yahoo = yahoo_symbol(data.get("ticker"), data.get("exchange"))

        def by_listing() -> uuid.UUID | None:
            if yahoo and yahoo.upper() in self.by_yahoo:
                found = self.by_yahoo[yahoo.upper()]
                if fits(found):
                    return found
            return None

        # A row naming its listing (IBKR) is matched to that line first: an ISIN mapping
        # (from a row without a listing) mustn't pull another line's trades onto it.
        listing = data.get("listing")
        steps: tuple[Callable[[], uuid.UUID | None], ...]
        if listing:
            steps = (
                lambda: mapped(listing),
                by_listing,
                lambda: mapped(isin),
                lambda: mapped(data.get("name")),
            )
        else:
            steps = (
                lambda: mapped(isin),
                lambda: mapped(data.get("symbol")),
                lambda: mapped(data.get("name")),
                by_listing,
            )
        for step in steps:
            found = step()
            if found is not None:
                return found
        if isin and isin in self.by_isin:
            candidates = self.by_isin[isin]
            # Prefer the line in the security's listing currency (a payment's currency may
            # differ, e.g. a USD dividend on a GBP line), then sterling lines.
            currency = data.get("price_currency") or data.get("currency")
            ranked = sorted(
                candidates,
                key=lambda i: (i.currency != currency, i.currency not in ("GBP", "GBX")),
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
    files: Sequence[object] | None = None,
) -> list[Resolution]:
    """Status for each (data, parse_error) row, in order. Rows whose data carries an `ignored`
    reason are reported as ignored. `files` names each row's file, for batches of several."""
    out: list[Resolution] = []
    seen_hashes: Counter[tuple[object, str]] = Counter()
    claimed: Counter[str] = Counter()  # copies of each row the new rows already supply
    seen_ids: set[str] = set()
    # A charge and its reversal paired in one file (both ignored) are skipped in every file:
    # another file may have the charge alone (its statement ran before the reversal).
    reversed_ids: set[str] = set()
    for data, _ in parsed:
        reverses = data.get("reverses")
        if reverses and data.get("ignored") and reverses not in existing_external_ids:
            reversed_ids.add(str(reverses))
            if data.get("external_id"):
                reversed_ids.add(str(data["external_id"]))
    for n, (data, parse_error) in enumerate(parsed):
        reverses = data.get("reverses")
        if reverses and reverses in existing_external_ids:
            out.append(Resolution(ImportRowStatus.ERROR, REVERSED_IN_LEDGER.format(reverses)))
            continue
        if not data.get("ignored") and data.get("external_id") in reversed_ids:
            out.append(Resolution(ImportRowStatus.IGNORED, REVERSED_ELSEWHERE))
            continue
        if data.get("ignored"):
            out.append(Resolution(ImportRowStatus.IGNORED, str(data["ignored"])))
            continue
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
        if external_id and external_id in existing_external_ids:
            out.append(
                Resolution(
                    ImportRowStatus.DUPLICATE, "Already imported (same ID)", instrument_id, digest
                )
            )
            continue
        if external_id and external_id in seen_ids:
            out.append(Resolution(ImportRowStatus.DUPLICATE, SAME_ID, instrument_id, digest))
            continue
        if not external_id:
            # The n-th identical row of a file is new unless the account already has n such
            # rows, or another file of the batch already supplied an n-th (overlapping files:
            # the file with the most copies decides).
            file = files[n] if files is not None else None
            occurrence = seen_hashes[(file, digest)]
            seen_hashes[(file, digest)] += 1
            if occurrence < existing_hashes.get(digest, 0):
                out.append(
                    Resolution(
                        ImportRowStatus.DUPLICATE, "Already in the ledger", instrument_id, digest
                    )
                )
                continue
            if occurrence < claimed[digest]:
                out.append(
                    Resolution(ImportRowStatus.DUPLICATE, IN_OTHER_FILE, instrument_id, digest)
                )
                continue
            claimed[digest] = occurrence + 1
        else:
            seen_ids.add(external_id)
        out.append(Resolution(ImportRowStatus.NEW, None, instrument_id, digest))
    _keep_links_whole(parsed, out)
    return out


SAME_ID = "Also earlier in this import (same ID)"
REVERSED_ELSEWHERE = "Charged and reversed the same day (seen in another file); skipped"
IN_OTHER_FILE = "Also in another file of this import"
ORPHAN_LEG = "The other side of this currency conversion can't be imported"
NOT_A_PAIR = "This currency conversion's ID is shared by other rows, so its two sides are unclear"
# A broker reversed a charge that an earlier import already added (`brokers.ibkr`).
REVERSED_IN_LEDGER = (
    "This reverses fee {}, which an earlier import added: delete that fee from the ledger"
)


def _keep_links_whole(
    parsed: Sequence[tuple[dict[str, Any], str | None]], out: list[Resolution]
) -> None:
    """Linked rows (both legs of a conversion) are committed together or not at all: if one
    isn't new (an error, or already imported), the new ones are errors."""
    groups: dict[str, list[int]] = {}
    for i, (data, _) in enumerate(parsed):
        if data.get("link"):
            groups.setdefault(str(data["link"]), []).append(i)
    for members in groups.values():
        # A leg repeated in the same file is a duplicate of a new leg, not a missing side.
        new_ids = {
            parsed[i][0].get("external_id") for i in members if out[i].status is ImportRowStatus.NEW
        }
        legs = [
            i
            for i in members
            if not (
                out[i].status is ImportRowStatus.DUPLICATE
                and parsed[i][0].get("external_id") in new_ids
            )
        ]
        # A conversion is exactly two legs (rows sharing a broker ID across different pairs
        # would otherwise commit three or more together).
        message = ORPHAN_LEG if len({out[i].status for i in legs}) > 1 else None
        if len(legs) != 2:
            message = NOT_A_PAIR
        if message:
            for i in legs:
                if out[i].status is ImportRowStatus.NEW:
                    out[i] = Resolution(ImportRowStatus.ERROR, message, out[i].instrument_id)
