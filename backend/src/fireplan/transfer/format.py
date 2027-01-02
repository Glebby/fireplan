"""The household export file, format version 1 (issue #43, ADR 0012).

Every household-owned table is either in the file or listed in `SKIPPED_TABLES` with the reason
(`test_transfer.py` checks that no table is forgotten). Secrets (IBKR Flex credentials) are never
in it. Money and other decimals are strings, as in the API (ADR 0002).

IDs are the exporting household's; an import gives every object a new one. Rows that nothing
references (symbols, allocation, prices, valuations, sync holds) are nested in their parent and
have no ID. Lists are sorted by content, so two exports of the same data differ only in IDs and
`exported_at`.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from fireplan.models import (
    AccountKind,
    AssetClass,
    ImportOrigin,
    ImportRowStatus,
    ImportStatus,
    InstrumentKind,
    PriceSource,
    ProviderIntegration,
    SymbolSource,
    TaxRegion,
    TransactionType,
    Wrapper,
)
from fireplan.schemas.types import CurrencyCode, DecimalStr

FORMAT = "fireplan-household"
FORMAT_VERSION = 1

# Household-owned tables that aren't exported, and why.
SKIPPED_TABLES = {
    "users": "logins belong to a deployment; the importing admin is the login",
    "invitations": "re-invite members after an import",
    "job_runs": "job history",
    "daily_valuations": "derived; the revalue after an import rebuilds them",
    "instrument_lookups": "a cache of online search results",
}

_Str = Annotated[str, StringConstraints(max_length=300)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HouseholdV1(_Model):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    base_currency: CurrencyCode
    jurisdiction: Annotated[str, StringConstraints(min_length=1, max_length=8)]
    instrument_lookup_enabled: bool


class PersonV1(_Model):
    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    date_of_birth: date
    tax_region: TaxRegion
    is_primary: bool
    created_at: AwareDatetime


class TagV1(_Model):
    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=60)]


class ProviderV1(_Model):
    """Without credentials: an IBKR provider needs its Flex token entered again."""

    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    integration: ProviderIntegration
    created_at: AwareDatetime


class ValuationV1(_Model):
    valuation_date: date
    value: DecimalStr
    note: _Str | None
    created_at: AwareDatetime


class AccountV1(_Model):
    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    wrapper: Wrapper
    kind: AccountKind
    provider_id: uuid.UUID | None
    broker_account_id: Annotated[str, StringConstraints(min_length=1, max_length=32)] | None
    currency: CurrencyCode
    owner_person_id: uuid.UUID | None
    include_in_planner: bool
    tag_ids: list[uuid.UUID]
    valuations: list[ValuationV1]
    # Held rows of undone IBKR syncs (`SyncHold.key_hash`; content hashes, no IDs in them).
    sync_holds: list[Annotated[str, StringConstraints(min_length=1, max_length=64)]]
    created_at: AwareDatetime


class SymbolV1(_Model):
    source: SymbolSource
    symbol: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class AllocationV1(_Model):
    asset_class: AssetClass
    weight: DecimalStr = Field(gt=0, le=1)


class PriceV1(_Model):
    price_date: date
    close: DecimalStr
    source: PriceSource


class InstrumentV1(_Model):
    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    isin: Annotated[str, StringConstraints(min_length=1, max_length=12)] | None
    kind: InstrumentKind
    currency: CurrencyCode
    price_source: PriceSource
    coupon_rate: DecimalStr | None
    maturity_date: date | None
    allocation_guessed: bool
    symbols: list[SymbolV1]
    allocation: list[AllocationV1]
    prices: list[PriceV1]
    created_at: AwareDatetime


class TransactionV1(_Model):
    id: uuid.UUID
    account_id: uuid.UUID
    type: TransactionType
    trade_date: date
    instrument_id: uuid.UUID | None
    quantity: DecimalStr | None
    price: DecimalStr | None
    amount: DecimalStr
    currency: CurrencyCode
    book_cost: DecimalStr | None
    description: _Str | None
    external_id: Annotated[str, StringConstraints(max_length=100)] | None
    link_id: uuid.UUID | None
    execution_order: int | None
    import_batch_id: uuid.UUID | None
    created_at: AwareDatetime


class ImportFileV1(_Model):
    id: uuid.UUID
    position: int = Field(ge=0)
    filename: Annotated[str, StringConstraints(max_length=255)]
    content_base64: str


class ImportRowV1(_Model):
    id: uuid.UUID
    file_id: uuid.UUID
    row_number: int
    file_row: int
    data: dict[str, Any]
    status: ImportRowStatus
    message: _Str | None
    instrument_id: uuid.UUID | None


class ImportBatchV1(_Model):
    id: uuid.UUID
    account_id: uuid.UUID
    source: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    filename: Annotated[str, StringConstraints(max_length=255)]
    options: dict[str, Any]
    status: ImportStatus
    origin: ImportOrigin
    created_at: AwareDatetime
    committed_at: AwareDatetime | None
    undone_at: AwareDatetime | None
    files: list[ImportFileV1]
    rows: list[ImportRowV1]


class ScenarioV1(_Model):
    id: uuid.UUID
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    is_default: bool
    params: dict[str, Any]
    snapshot: list[dict[str, Any]] | None
    snapshot_at: AwareDatetime | None
    created_at: AwareDatetime


class HouseholdExportV1(_Model):
    format: Literal["fireplan-household"]
    format_version: Literal[1]
    exported_at: AwareDatetime
    household: HouseholdV1
    people: list[PersonV1]
    tags: list[TagV1]
    providers: list[ProviderV1]
    accounts: list[AccountV1]
    instruments: list[InstrumentV1]
    import_batches: list[ImportBatchV1]
    transactions: list[TransactionV1]
    scenarios: list[ScenarioV1]
