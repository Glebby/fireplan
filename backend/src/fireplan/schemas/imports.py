"""API models for imports (staged -> previewed -> committed -> undone)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from pydantic import Field, StringConstraints, field_validator

from fireplan.models import ImportRowStatus, ImportStatus
from fireplan.portfolio.importing import DATE_FORMATS, ImportField
from fireplan.schemas.types import ApiModel


class ImportOptions(ApiModel):
    mapping: dict[ImportField, str] | None = Field(
        default=None, description="Column header for each field; omit to auto-detect."
    )
    date_format: str | None = Field(
        default=None, description="strftime pattern; omit to try common formats (UK first)."
    )

    @field_validator("date_format")
    @classmethod
    def _known_format(cls, value: str | None) -> str | None:
        if value is not None and value not in DATE_FORMATS:
            raise ValueError(f"use one of: {', '.join(DATE_FORMATS)}")
        return value


class ImportBatchOut(ApiModel):
    id: uuid.UUID
    account_id: uuid.UUID
    source: str
    filename: str
    status: ImportStatus
    created_at: datetime
    committed_at: datetime | None
    undone_at: datetime | None
    counts: dict[ImportRowStatus, int]
    transactions: int = Field(description="Transactions currently in the ledger from this batch.")


class ImportRowOut(ApiModel):
    row_number: int
    status: ImportRowStatus
    message: str | None
    instrument_id: uuid.UUID | None
    data: dict[str, Any] = Field(
        description="Normalised fields (type, trade_date, quantity, amount, currency, isin, "
        "symbol, name, ...) as strings, plus `raw` (the original cells)."
    )


class UnmappedInstrumentOut(ApiModel):
    key: str = Field(description="ISIN, or the symbol when there is no ISIN.")
    isin: str | None
    symbol: str | None
    name: str | None
    currency: str | None
    rows: int


class ImportPreviewOut(ApiModel):
    batch: ImportBatchOut
    headers: list[str]
    mapping: dict[ImportField, str]
    date_format: str | None
    missing_fields: list[ImportField] = Field(description="Required fields with no column.")
    rows: list[ImportRowOut]
    unmapped: list[UnmappedInstrumentOut]


class InstrumentMappingIn(ApiModel):
    key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    instrument_id: uuid.UUID


class ImportCommitIn(ApiModel):
    skip_invalid: bool = Field(
        default=False, description="Commit the new rows even if some rows are errors/unmapped."
    )


class ImportCommitOut(ApiModel):
    batch: ImportBatchOut
    created: int
