"""API models for imports (staged -> previewed -> committed -> undone)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import Field, StringConstraints, field_validator, model_validator

from fireplan.models import ImportOrigin, ImportRowStatus, ImportStatus, InstrumentKind
from fireplan.portfolio.importing import DATE_FORMATS, ImportField, ImportSource
from fireplan.schemas.portfolio import CashBalanceOut, OnlineRef
from fireplan.schemas.types import ApiModel, DecimalOut


class ImportOptions(ApiModel):
    source: ImportSource | None = Field(
        default=None,
        description="File format; omit to detect it from the header (broker formats first, "
        "else the generic CSV importer).",
    )
    mapping: dict[ImportField, str] | None = Field(
        default=None,
        description="Generic CSV only: column header for each field; omit to auto-detect.",
    )
    date_format: str | None = Field(
        default=None,
        description="Generic CSV only: strftime pattern; omit to try common formats (UK first).",
    )

    @field_validator("date_format")
    @classmethod
    def _known_format(cls, value: str | None) -> str | None:
        if value is not None and value not in DATE_FORMATS:
            raise ValueError(f"use one of: {', '.join(DATE_FORMATS)}")
        return value


class ImportFileOut(ApiModel):
    id: uuid.UUID
    filename: str
    rows: int = Field(description="Staged rows from this file.")


class ImportBatchOut(ApiModel):
    id: uuid.UUID
    account_id: uuid.UUID
    source: ImportSource
    filename: str = Field(description="The first file's name.")
    files: list[ImportFileOut] = Field(description="In upload order; one or more.")
    status: ImportStatus
    origin: ImportOrigin = Field(
        description="`sync`: fetched by the IBKR Flex sync. A staged sync batch had rows that "
        "didn't resolve, so it wasn't committed automatically and needs review."
    )
    created_at: datetime
    committed_at: datetime | None
    undone_at: datetime | None
    counts: dict[ImportRowStatus, int]
    transactions: int = Field(description="Transactions currently in the ledger from this batch.")
    sync_note: str | None = Field(
        default=None,
        description="A staged sync import: why the sync didn't commit it (as of the last sync).",
    )


class ImportRowOut(ApiModel):
    row_number: int = Field(description="Order of the batch's combined rows.")
    file_id: uuid.UUID
    file_row: int = Field(description="The row's number in its own file.")
    status: ImportRowStatus
    message: str | None
    instrument_id: uuid.UUID | None
    data: dict[str, Any] = Field(
        description="Normalised fields (type, trade_date, quantity, amount, currency, isin, "
        "symbol, name, ...) as strings, plus `raw` (the original cells)."
    )


class InstrumentSuggestionOut(ApiModel):
    """A likely instrument for an unmapped key: a household instrument, a catalogue line, or a
    listing found online (ADR 0009)."""

    source: Literal["household", "catalogue", "online"]
    instrument_id: uuid.UUID | None
    catalogue_ticker: str | None
    name: str
    currency: str | None = Field(
        description="Quote currency; null for an online listing whose currency isn't known yet."
    )
    isin: str | None
    score: int = Field(
        ge=0, le=100, description="Rough name similarity, 0-100 (100: same ISIN or ticker)."
    )
    provider: Literal["yahoo", "eodhd"] | None = Field(default=None, description="Online only.")
    symbol: str | None = Field(default=None, description="Online only: the provider's symbol.")
    ticker: str | None = Field(default=None, description="Online only.")
    exchange: str | None = Field(default=None, description="Online only.")
    kind: InstrumentKind | None = Field(default=None, description="Online only.")


class UnmappedInstrumentOut(ApiModel):
    key: str = Field(
        description="The listing when the file gives one (IBKR), else the ISIN, else the "
        "symbol, else the name."
    )
    isin: str | None
    symbol: str | None
    name: str | None
    ticker: str | None = Field(description="Exchange ticker, when the file gives one.")
    exchange: str | None
    currency: str | None = Field(description="Quote currency the file suggests.")
    rows: int
    suggestions: list[InstrumentSuggestionOut] = Field(
        description="Name matches for keys without an ISIN (a catalogue line with the same "
        "ticker first), then listings found online; never applied automatically."
    )
    create_default: bool = Field(
        description="Included when 'create instruments' is called without keys: it has an "
        "ISIN or ticker, or nothing (online either) resembles its name."
    )


class MappedInstrumentOut(ApiModel):
    """A name, symbol or ISIN in this file that resolved to an instrument."""

    key: str
    instrument_id: uuid.UUID
    rows: int
    remembered: bool = Field(
        description="Via a saved mapping (else an ISIN or ticker); saving one overrides either."
    )
    warning: str | None = Field(description="Set when the rows' prices don't fit the instrument.")


class ImportPositionOut(ApiModel):
    instrument_id: uuid.UUID
    quantity_before: DecimalOut
    quantity_after: DecimalOut
    value_after_base: DecimalOut | None = Field(
        description="Units at the latest price, else book cost (as in the total)."
    )
    priced_by: Literal["market", "trade", "book_cost"] | None = Field(
        default=None,
        description="How value_after_base was found: a market close, the last trade price "
        "(no market price yet), or book cost (no price or FX). null when no units are held.",
    )
    price_date: date | None = Field(
        default=None, description="Date of the market close or trade price used."
    )


class ImportEffectOut(ApiModel):
    """The account's calculated value now and after committing the batch's new rows, valued at
    the latest prices on `as_of` (as on the account page)."""

    as_of: date
    base_currency: str
    value_before: DecimalOut
    value_after: DecimalOut
    estimated: bool = Field(description="Some value used a trade price, book cost or no FX.")
    cash_before: list[CashBalanceOut]
    cash_after: list[CashBalanceOut]
    cash_tracked_from_after: date | None = Field(
        description="null = the account still won't track cash after the import (ADR 0008)."
    )
    positions: list[ImportPositionOut] = Field(
        description="Instruments held before or after, or touched by the import."
    )
    warnings: list[str]


class ImportPreviewOut(ApiModel):
    batch: ImportBatchOut
    headers: list[str]
    mapping: dict[ImportField, str]
    date_format: str | None
    missing_fields: list[ImportField] = Field(description="Required fields with no column.")
    rows: list[ImportRowOut]
    unmapped: list[UnmappedInstrumentOut]
    mapped: list[MappedInstrumentOut]
    effect: ImportEffectOut | None = Field(
        description="Account value now vs after commit; null once committed or undone."
    )


class InstrumentMappingIn(ApiModel):
    """Map `key` to a household instrument, a catalogue line, or a listing found online (the
    instrument is created first if the household doesn't have it)."""

    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    instrument_id: uuid.UUID | None = None
    catalogue_ticker: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)] | None
    ) = None
    online: OnlineRef | None = None

    @model_validator(mode="after")
    def _one_target(self) -> InstrumentMappingIn:
        targets = (self.instrument_id, self.catalogue_ticker, self.online)
        if sum(t is not None for t in targets) != 1:
            raise ValueError("give exactly one of instrument_id, catalogue_ticker or online")
        return self


class CreateInstrumentsIn(ApiModel):
    keys: list[str] | None = Field(
        default=None,
        description="Unmapped keys to create instruments for; omit for those with "
        "`create_default`.",
    )


class ImportCommitIn(ApiModel):
    skip_invalid: bool = Field(
        default=False, description="Commit the new rows even if some rows are errors/unmapped."
    )
    skip_held: bool = Field(
        default=False,
        description="Leave out held rows (from an import the user undid); else they're added.",
    )


class ImportCommitOut(ApiModel):
    batch: ImportBatchOut
    created: int
    prices_recorded: int = Field(
        default=0, description="Holdings files: broker prices saved for manually priced funds."
    )
