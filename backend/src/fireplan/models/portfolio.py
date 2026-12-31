"""Portfolio ledger: accounts, instruments, transactions, valuations, prices, FX.

See ADR 0002 (money) and ADR 0006 (ledger conventions).
"""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from fireplan.models.base import Base, CreatedAt, Money, Rate, UUIDPrimaryKey, str_enum

# --- enums --------------------------------------------------------------------------------


class Wrapper(enum.StrEnum):
    """UK tax wrapper (or account type) of an account."""

    ISA = "isa"
    LISA = "lisa"
    SIPP = "sipp"
    WORKPLACE_DC = "workplace_dc"
    GIA = "gia"
    CASH = "cash"
    DB_PENSION = "db_pension"
    PROPERTY = "property"
    OTHER = "other"


class ProviderIntegration(enum.StrEnum):
    """Which broker integration a provider has (import formats, IBKR Flex sync). ADR 0008."""

    NONE = "none"
    AJBELL = "ajbell"
    HL = "hl"
    IBKR = "ibkr"


class AccountKind(enum.StrEnum):
    """`ledger` accounts hold transactions; `manual` accounts hold dated valuations only."""

    LEDGER = "ledger"
    MANUAL = "manual"


class AssetClass(enum.StrEnum):
    """Planner asset classes. Market presets (M3) give returns/volatility per class."""

    UK_EQUITY = "uk_equity"
    GLOBAL_EQUITY = "global_equity"  # developed markets, including all-world funds' DM share
    EM_EQUITY = "em_equity"
    UK_GILTS = "uk_gilts"
    UK_INDEX_LINKED_GILTS = "uk_index_linked_gilts"
    GLOBAL_BONDS = "global_bonds"  # GBP-hedged aggregate
    CORPORATE_BONDS = "corporate_bonds"
    CASH = "cash"
    PROPERTY = "property"
    COMMODITIES = "commodities"
    OTHER = "other"


class InstrumentKind(enum.StrEnum):
    ETF = "etf"
    FUND = "fund"
    STOCK = "stock"
    BOND = "bond"
    OTHER = "other"


class PriceSource(enum.StrEnum):
    YAHOO = "yahoo"
    EODHD = "eodhd"
    MANUAL = "manual"


class SymbolSource(enum.StrEnum):
    """Where a symbol comes from: a price provider, or an import source (remembered mappings)."""

    YAHOO = "yahoo"
    EODHD = "eodhd"
    CSV = "csv"
    AJBELL = "ajbell"
    HL = "hl"
    IBKR = "ibkr"


PRICE_SYMBOL_SOURCES = frozenset({SymbolSource.YAHOO, SymbolSource.EODHD})


class TransactionType(enum.StrEnum):
    BUY = "buy"
    SELL = "sell"
    DIVIDEND = "dividend"
    INTEREST = "interest"
    FEE = "fee"
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    FX = "fx"
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"
    OPENING_POSITION = "opening_position"
    SPLIT = "split"
    CONVERSION_OUT = "conversion_out"
    CONVERSION_IN = "conversion_in"
    # Reconciles the account's cash to a known balance; starts cash tracking (ADR 0008).
    CASH_ADJUSTMENT = "cash_adjustment"


class ImportStatus(enum.StrEnum):
    STAGED = "staged"
    COMMITTED = "committed"
    UNDONE = "undone"


class ImportOrigin(enum.StrEnum):
    """How a batch's files arrived: uploaded by a user, or fetched by a broker sync."""

    UPLOAD = "upload"
    SYNC = "sync"


class ImportRowStatus(enum.StrEnum):
    NEW = "new"
    DUPLICATE = "duplicate"
    UNMAPPED = "unmapped"
    ERROR = "error"
    IGNORED = "ignored"  # recognised but never imported (e.g. AJ Bell ERI rows)
    # A synced row the user removed before (an undone import): waits for their decision
    HELD = "held"


class JobStatus(enum.StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


# --- accounts -----------------------------------------------------------------------------

account_tags = Table(
    "account_tags",
    Base.metadata,
    Column("account_id", ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True),
)


class Tag(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("household_id", "name"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(60))


class Provider(UUIDPrimaryKey, CreatedAt, Base):
    """A platform, broker, bank or pension provider that holds accounts (ADR 0008)."""

    __tablename__ = "providers"
    # Names are unique per household ignoring case ("AJ Bell" and "aj bell" are one provider).
    __table_args__ = (
        Index(
            "uq_providers_household_lower_name", "household_id", text("lower(name)"), unique=True
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    integration: Mapped[ProviderIntegration] = mapped_column(
        str_enum(ProviderIntegration, "provider_integration"),
        default=ProviderIntegration.NONE,
        server_default=ProviderIntegration.NONE.value,
    )
    # Integration secrets (IBKR Flex token and query ID), encrypted with `SecretBox`. Never
    # returned by the API or logged.
    credentials_encrypted: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Account(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "accounts"
    # A broker account ID belongs to one account: imports and syncs are routed by it.
    __table_args__ = (
        Index(
            "uq_accounts_household_broker_account_id",
            "household_id",
            "broker_account_id",
            unique=True,
            postgresql_where=text("broker_account_id IS NOT NULL"),
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    wrapper: Mapped[Wrapper] = mapped_column(str_enum(Wrapper, "wrapper"))
    kind: Mapped[AccountKind] = mapped_column(str_enum(AccountKind, "account_kind"))
    # NO ACTION rather than RESTRICT, so deleting a household (which cascades to both tables in
    # one statement) works. The API refuses to delete a provider that accounts use.
    provider_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("providers.id"), index=True)
    # The broker's own account number (IBKR "U1234567"): which statement in a file is this one.
    broker_account_id: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(3))
    # NULL owner = held jointly by the household's people.
    owner_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), index=True
    )
    include_in_planner: Mapped[bool] = mapped_column(server_default=text("true"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    tags: Mapped[list[Tag]] = relationship(
        secondary=account_tags, lazy="selectin", order_by=Tag.name
    )
    provider: Mapped[Provider | None] = relationship(lazy="selectin")


class AccountValuation(UUIDPrimaryKey, CreatedAt, Base):
    """A dated value for a manual account, in the account's currency. Step-wise between entries."""

    __tablename__ = "account_valuations"
    __table_args__ = (UniqueConstraint("account_id", "valuation_date"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    valuation_date: Mapped[date]
    value: Mapped[Money]
    note: Mapped[str | None] = mapped_column(String(300))


# --- instruments --------------------------------------------------------------------------


class Instrument(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "instruments"
    __table_args__ = (
        Index(
            "uq_instruments_household_isin_currency",
            "household_id",
            "isin",
            "currency",
            unique=True,
            postgresql_where=text("isin IS NOT NULL"),
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    isin: Mapped[str | None] = mapped_column(String(12))
    kind: Mapped[InstrumentKind] = mapped_column(str_enum(InstrumentKind, "instrument_kind"))
    # Quote currency of prices. GBX (pence) is its own code (ADR 0002).
    currency: Mapped[str] = mapped_column(String(3))
    price_source: Mapped[PriceSource] = mapped_column(str_enum(PriceSource, "price_source"))
    coupon_rate: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))  # % per year
    maturity_date: Mapped[date | None]
    # The asset-class split was guessed from the name (ADR 0009) and the user hasn't saved one.
    allocation_guessed: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())

    symbols: Mapped[list[InstrumentSymbol]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="(InstrumentSymbol.source, InstrumentSymbol.symbol)",
    )
    allocation: Mapped[list[InstrumentAllocation]] = relationship(
        lazy="selectin",
        cascade="all, delete-orphan",
        order_by="InstrumentAllocation.weight.desc()",
    )

    def symbol_for(self, source: SymbolSource | str) -> str | None:
        return next((s.symbol for s in self.symbols if s.source == source), None)


class InstrumentSymbol(Base):
    """A provider/broker symbol for an instrument (price lookup, remembered import mappings)."""

    __tablename__ = "instrument_symbols"
    __table_args__ = (UniqueConstraint("household_id", "source", "symbol"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("households.id", ondelete="CASCADE"))
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[SymbolSource] = mapped_column(str_enum(SymbolSource, "symbol_source"))
    # Up to 200: some brokers (AJ Bell) identify instruments only by their description.
    symbol: Mapped[str] = mapped_column(String(200))


class InstrumentAllocation(Base):
    """Fixed asset-class split of an instrument; weights sum to 1."""

    __tablename__ = "instrument_allocations"
    __table_args__ = (CheckConstraint("weight > 0 AND weight <= 1", name="weight_range"),)

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True
    )
    asset_class: Mapped[AssetClass] = mapped_column(
        str_enum(AssetClass, "asset_class", length=32), primary_key=True
    )
    weight: Mapped[Decimal] = mapped_column(Numeric(7, 6))


class Price(Base):
    """Daily close in the instrument's currency."""

    __tablename__ = "prices"

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), primary_key=True
    )
    price_date: Mapped[date] = mapped_column(primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    close: Mapped[Money]
    source: Mapped[PriceSource] = mapped_column(str_enum(PriceSource, "price_source"))


class InstrumentLookup(UUIDPrimaryKey, Base):
    """Cached online instrument search results (ADR 0009). Holds only what was sent (a fund
    name, ticker or ISIN) and the provider's public listing data; entries expire after 30 days."""

    __tablename__ = "instrument_lookups"
    __table_args__ = (UniqueConstraint("household_id", "provider", "query"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(16))
    query: Mapped[str] = mapped_column(String(200))  # normalised
    results: Mapped[Any] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now())


class FxRate(Base):
    """ECB reference rate: 1 EUR = `per_eur` units of `currency`. Global (not household data)."""

    __tablename__ = "fx_rates"

    rate_date: Mapped[date] = mapped_column(primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    per_eur: Mapped[Rate]


# --- ledger -------------------------------------------------------------------------------


class Transaction(UUIDPrimaryKey, CreatedAt, Base):
    """One ledger entry on one account (ADR 0006).

    `quantity` is the signed change in units of `instrument`; `amount` is the signed change in
    cash, in `currency`. Holdings and cash balances are plain sums.
    """

    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_transactions_account_date", "account_id", "trade_date"),
        Index("ix_transactions_account_dedupe", "account_id", "dedupe_hash"),
        Index(
            "uq_transactions_account_external_id",
            "account_id",
            "external_id",
            unique=True,
            postgresql_where=text("external_id IS NOT NULL"),
        ),
    )

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    type: Mapped[TransactionType] = mapped_column(str_enum(TransactionType, "transaction_type"))
    trade_date: Mapped[date]
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))  # informational
    amount: Mapped[Money]
    currency: Mapped[str] = mapped_column(String(3))
    # Book cost (in `currency`) of units arriving without a cash leg (opening position, transfer).
    book_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    description: Mapped[str | None] = mapped_column(String(300))
    external_id: Mapped[str | None] = mapped_column(String(100))
    dedupe_hash: Mapped[str] = mapped_column(String(64))
    # Pairs the legs of an FX conversion or an inter-account transfer.
    link_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    execution_order: Mapped[int | None] = mapped_column()
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("import_batches.id", ondelete="CASCADE"), index=True
    )


# --- imports ------------------------------------------------------------------------------


class ImportBatch(UUIDPrimaryKey, CreatedAt, Base):
    """One or more uploaded files of one format (`files`): staged rows -> one combined preview
    -> commit -> (optional) undo."""

    __tablename__ = "import_batches"

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(255))  # the first file's (shown in lists)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    status: Mapped[ImportStatus] = mapped_column(str_enum(ImportStatus, "import_status"))
    origin: Mapped[ImportOrigin] = mapped_column(
        str_enum(ImportOrigin, "import_origin"),
        default=ImportOrigin.UPLOAD,
        server_default=ImportOrigin.UPLOAD.value,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    committed_at: Mapped[datetime | None]
    undone_at: Mapped[datetime | None]

    rows: Mapped[list[ImportRow]] = relationship(
        lazy="raise",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ImportRow.row_number",
    )


class ImportFile(UUIDPrimaryKey, Base):
    """A file of an import batch, with its original bytes for re-parsing (decision 51)."""

    __tablename__ = "import_files"
    __table_args__ = (UniqueConstraint("batch_id", "position"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)  # upload order
    filename: Mapped[str] = mapped_column(String(255))
    raw: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class ImportRow(UUIDPrimaryKey, Base):
    """A parsed row of a staged import. `data` holds normalised transaction fields as strings.
    `row_number` orders the batch's combined rows; `file_row` is the row's number in its file."""

    __tablename__ = "import_rows"
    __table_args__ = (UniqueConstraint("batch_id", "row_number"),)

    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("import_batches.id", ondelete="CASCADE"))
    file_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("import_files.id", ondelete="CASCADE"), index=True
    )
    row_number: Mapped[int] = mapped_column(Integer)
    file_row: Mapped[int] = mapped_column(Integer)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[ImportRowStatus] = mapped_column(str_enum(ImportRowStatus, "import_row_status"))
    message: Mapped[str | None] = mapped_column(String(300))
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL")
    )
    dedupe_hash: Mapped[str | None] = mapped_column(String(64))


class SyncHold(Base):
    """A new row (`ibkr.row_key`) of an undone IBKR import the user then discarded: in later
    sync imports that row is held for the user's decision, as while the import was undone
    (issue #13)."""

    __tablename__ = "sync_holds"

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )


# --- jobs & derived data ------------------------------------------------------------------


class JobRun(UUIDPrimaryKey, Base):
    """History of background job runs, shown in the UI. Stats are counts only, never amounts."""

    __tablename__ = "job_runs"
    __table_args__ = (Index("ix_job_runs_task_started", "task", "started_at"),)

    # NULL for global jobs (FX rates).
    household_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    task: Mapped[str] = mapped_column(String(40))
    status: Mapped[JobStatus] = mapped_column(str_enum(JobStatus, "job_status"))
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(String(300))


class DailyValuation(Base):
    """Materialised value of each account per calendar day, in the household base currency."""

    __tablename__ = "daily_valuations"

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    valuation_date: Mapped[date] = mapped_column(primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("households.id", ondelete="CASCADE"), index=True
    )
    currency: Mapped[str] = mapped_column(String(3))
    value: Mapped[Money]
    # Cumulative external flows (deposits - withdrawals, transfers, opening positions).
    net_contributions: Mapped[Money]
    # True when some holding had no price on or before this date (valued at book cost instead).
    estimated: Mapped[bool] = mapped_column(server_default=text("false"))
