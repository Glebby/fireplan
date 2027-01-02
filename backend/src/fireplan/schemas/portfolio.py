"""API request/response models: accounts, tags, instruments, ledger, valuations, prices."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator

from fireplan.models import (
    AccountKind,
    AssetClass,
    InstrumentKind,
    JobStatus,
    PriceSource,
    ProviderIntegration,
    SymbolSource,
    TransactionType,
    Wrapper,
)
from fireplan.portfolio.performance import Period
from fireplan.schemas.types import ApiModel, CurrencyCode, DecimalOut, DecimalStr, Name

TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
ProviderName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Isin = Annotated[
    str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Z]{2}[A-Z0-9]{9}\d$")
]
Symbol = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
BrokerAccountId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_upper=True,
        min_length=1,
        max_length=32,
        pattern=r"^[A-Za-z0-9_-]+$",
    ),
]

# --- tags ---------------------------------------------------------------------------------


class TagOut(ApiModel):
    id: uuid.UUID
    name: str


class TagCreate(ApiModel):
    name: TagName


# --- providers ----------------------------------------------------------------------------


class ProviderRefOut(ApiModel):
    id: uuid.UUID
    name: str
    integration: ProviderIntegration


class ProviderOut(ProviderRefOut):
    accounts: int = Field(
        description="Accounts held with it; only unused providers can be deleted."
    )
    has_credentials: bool = Field(
        description="IBKR: a Flex token and query ID are saved, so the daily sync runs."
    )


class BuiltinProviderOut(ApiModel):
    name: str
    integration: ProviderIntegration


class ProviderCreate(ApiModel):
    name: ProviderName
    integration: ProviderIntegration = ProviderIntegration.NONE


class ProviderUpdate(ApiModel):
    name: ProviderName | None = None
    integration: ProviderIntegration | None = None


class ProviderCredentialsIn(ApiModel):
    """IBKR Flex Web Service token and Activity Flex Query ID. Stored encrypted; never returned."""

    token: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9]{1,100}$")]
    query_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^\d{1,20}$")]


# --- accounts -----------------------------------------------------------------------------


class AccountOut(ApiModel):
    id: uuid.UUID
    name: str
    wrapper: Wrapper
    kind: AccountKind
    provider: ProviderRefOut | None
    broker_account_id: str | None = Field(
        description="The broker's account number (IBKR: U1234567); statements are routed by it."
    )
    currency: str
    owner_person_id: uuid.UUID | None = Field(description="null = held jointly")
    include_in_planner: bool
    tags: list[TagOut]
    created_at: datetime


class AccountCreate(ApiModel):
    # Unknown fields are refused, so a client still sending the old free-text `provider` gets
    # a validation error rather than an account without a provider.
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    name: Name
    wrapper: Wrapper
    kind: AccountKind | None = Field(
        default=None, description="Defaults to manual for workplace/DB pensions, cash, property."
    )
    provider_id: uuid.UUID | None = None
    broker_account_id: BrokerAccountId | None = Field(
        default=None, description="Unique per household. Saved by the first IBKR upload if unset."
    )
    currency: CurrencyCode | None = Field(
        default=None, description="Defaults to the base currency."
    )
    owner_person_id: uuid.UUID | None = None
    include_in_planner: bool | None = Field(
        default=None, description="Defaults to false for property and DB pensions."
    )
    tag_ids: list[uuid.UUID] = Field(default_factory=list)


class AccountUpdate(ApiModel):
    model_config = ConfigDict(from_attributes=True, extra="forbid")  # see AccountCreate

    name: Name | None = None
    wrapper: Wrapper | None = None
    kind: AccountKind | None = None
    provider_id: uuid.UUID | None = None
    broker_account_id: BrokerAccountId | None = Field(default=None, description="null clears it")
    currency: CurrencyCode | None = None
    owner_person_id: uuid.UUID | None = None
    include_in_planner: bool | None = None
    tag_ids: list[uuid.UUID] | None = None


# --- instruments --------------------------------------------------------------------------


class SymbolIn(ApiModel):
    source: SymbolSource
    symbol: Symbol


class SymbolOut(ApiModel):
    source: SymbolSource
    symbol: str


class AllocationIn(ApiModel):
    asset_class: AssetClass
    weight: DecimalStr = Field(description="Fraction in (0, 1]; weights sum to 1.")


class AllocationOut(ApiModel):
    asset_class: AssetClass
    weight: DecimalStr


def _check_allocation(value: list[AllocationIn] | None) -> list[AllocationIn] | None:
    if value is None:
        return value
    if not value:
        raise ValueError("give at least one asset class")
    classes = [a.asset_class for a in value]
    if len(set(classes)) != len(classes):
        raise ValueError("each asset class may appear once")
    if any(not (0 < a.weight <= 1) for a in value):
        raise ValueError("weights must be between 0 and 1")
    if sum(a.weight for a in value) != 1:
        raise ValueError("weights must sum to 1")
    return value


def _check_symbols(value: list[SymbolIn] | None) -> list[SymbolIn] | None:
    if value is None:
        return value
    pairs = [(s.source, s.symbol) for s in value]
    if len(set(pairs)) != len(pairs):
        raise ValueError("duplicate symbol")
    for source in (SymbolSource.YAHOO, SymbolSource.EODHD):
        if sum(1 for s in value if s.source == source) > 1:
            raise ValueError(f"at most one {source.value} symbol")
    return value


class InstrumentOut(ApiModel):
    id: uuid.UUID
    name: str
    isin: str | None
    kind: InstrumentKind
    currency: str
    price_source: PriceSource
    coupon_rate: DecimalStr | None
    maturity_date: date | None
    symbols: list[SymbolOut]
    allocation: list[AllocationOut]
    allocation_guessed: bool = Field(
        description="The asset-class split was guessed from the name; saving one clears it."
    )


class OnlineRef(ApiModel):
    """A listing from an earlier online search (`GET /instruments/lookup` or an import)."""

    provider: Literal["yahoo", "eodhd"]
    symbol: Symbol


class LookupHitOut(ApiModel):
    provider: Literal["yahoo", "eodhd"]
    symbol: str = Field(description="Provider-native symbol, e.g. VUSA.L (Yahoo), VUSA.LSE.")
    ticker: str
    exchange: str | None
    name: str
    kind: InstrumentKind
    currency: str | None = Field(description="Quote currency; null when the search didn't say.")
    isin: str | None
    allocation: list[AllocationOut] = Field(description="Asset-class split guessed from the name.")


class InstrumentLookupOut(ApiModel):
    query: str = Field(description="What was searched for (normalised).")
    hits: list[LookupHitOut] = Field(description="LSE listings first, then sterling ones.")


class InstrumentCreate(ApiModel):
    """Omitted fields are filled from the built-in catalogue when the ISIN (or `catalogue_ticker`)
    matches a catalogue entry. With `online`, everything comes from that search result (the
    asset-class split is guessed) and the other fields are ignored."""

    catalogue_ticker: Symbol | None = None
    online: OnlineRef | None = None
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    isin: Isin | None = None
    kind: InstrumentKind | None = None
    currency: CurrencyCode | None = None
    price_source: PriceSource | None = None
    coupon_rate: DecimalStr | None = None
    maturity_date: date | None = None
    symbols: list[SymbolIn] | None = None
    allocation: list[AllocationIn] | None = None

    _alloc = field_validator("allocation")(_check_allocation)
    _symbols = field_validator("symbols")(_check_symbols)

    @model_validator(mode="after")
    def _one_source(self) -> InstrumentCreate:
        if self.online is not None and self.catalogue_ticker is not None:
            raise ValueError("give catalogue_ticker or online, not both")
        return self


class InstrumentUpdate(ApiModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    isin: Isin | None = None
    kind: InstrumentKind | None = None
    currency: CurrencyCode | None = None
    price_source: PriceSource | None = None
    coupon_rate: DecimalStr | None = None
    maturity_date: date | None = None
    symbols: list[SymbolIn] | None = None
    allocation: list[AllocationIn] | None = None

    _alloc = field_validator("allocation")(_check_allocation)
    _symbols = field_validator("symbols")(_check_symbols)


class CatalogueEntryOut(ApiModel):
    ticker: str
    name: str
    isin: str
    kind: InstrumentKind
    currency: str
    yahoo_symbol: str | None
    allocation: list[AllocationOut]


# --- prices -------------------------------------------------------------------------------


class PriceOut(ApiModel):
    price_date: date
    close: DecimalStr
    source: PriceSource


class PriceIn(ApiModel):
    price_date: date
    close: DecimalStr

    @field_validator("close")
    @classmethod
    def _positive(cls, value: DecimalStr) -> DecimalStr:
        if value <= 0:
            raise ValueError("price must be positive")
        return value


# --- ledger -------------------------------------------------------------------------------


class TransactionOut(ApiModel):
    id: uuid.UUID
    account_id: uuid.UUID
    type: TransactionType
    trade_date: date
    instrument_id: uuid.UUID | None
    quantity: DecimalStr | None = Field(description="Signed change in units.")
    price: DecimalStr | None
    amount: DecimalStr = Field(description="Signed change in cash, in `currency`.")
    currency: str
    book_cost: DecimalStr | None
    description: str | None
    external_id: str | None
    link_id: uuid.UUID | None
    import_batch_id: uuid.UUID | None
    created_at: datetime


class TransactionIn(ApiModel):
    """Signed values: `quantity` is the change in units, `amount` the change in cash.
    A buy has quantity > 0 and amount < 0; a sell the opposite (see ADR 0006)."""

    type: TransactionType
    trade_date: date
    instrument_id: uuid.UUID | None = None
    quantity: DecimalStr | None = None
    price: DecimalStr | None = None
    amount: DecimalStr = Decimal(0)
    currency: CurrencyCode | None = Field(default=None, description="Defaults to the account's.")
    book_cost: DecimalStr | None = None
    description: Note | None = None
    external_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = (
        None
    )


class TransactionUpdate(TransactionIn):
    pass


class FxConversionIn(ApiModel):
    """Two linked `fx` legs on one account: `sell_amount` of `sell_currency` became
    `buy_amount` of `buy_currency`. Both amounts positive."""

    trade_date: date
    sell_currency: CurrencyCode
    sell_amount: DecimalStr
    buy_currency: CurrencyCode
    buy_amount: DecimalStr
    description: Note | None = None

    @model_validator(mode="after")
    def _check(self) -> FxConversionIn:
        if self.sell_amount <= 0 or self.buy_amount <= 0:
            raise ValueError("amounts must be positive")
        if self.sell_currency == self.buy_currency:
            raise ValueError("currencies must differ")
        return self


class TransferIn(ApiModel):
    """Cash (amount) or units (instrument_id + quantity) moved between two ledger accounts.
    Creates linked transfer_out / transfer_in transactions."""

    trade_date: date
    to_account_id: uuid.UUID
    amount: DecimalStr | None = None
    currency: CurrencyCode | None = None
    instrument_id: uuid.UUID | None = None
    quantity: DecimalStr | None = None
    book_cost: DecimalStr | None = None
    description: Note | None = None

    @model_validator(mode="after")
    def _check(self) -> TransferIn:
        cash = self.amount is not None
        units = self.instrument_id is not None or self.quantity is not None
        if cash == units:
            raise ValueError("give either an amount, or an instrument and quantity")
        if cash and self.amount is not None and self.amount <= 0:
            raise ValueError("amount must be positive")
        if units and (self.instrument_id is None or self.quantity is None or self.quantity <= 0):
            raise ValueError("give an instrument and a positive quantity")
        return self


# --- corporate actions --------------------------------------------------------------------


class ApplySplitIn(ApiModel):
    """Apply a stock split/consolidation to every account holding the instrument."""

    instrument_id: uuid.UUID
    effective_date: date
    ratio_to: int = Field(ge=1, description="New shares per `ratio_from` old shares.")
    ratio_from: int = Field(ge=1, description="Old shares being replaced.")

    @model_validator(mode="after")
    def _check(self) -> ApplySplitIn:
        if self.ratio_to == self.ratio_from:
            raise ValueError("the ratio must change the number of shares")
        return self


class ApplySplitOut(ApiModel):
    transactions: list[TransactionOut] = Field(description="SPLIT transactions created.")


class MergePreviewOut(ApiModel):
    """What merging `source` into `target` would change."""

    source_id: uuid.UUID
    target_id: uuid.UUID
    transactions: int = Field(description="Transactions repointed.")
    prices: int = Field(description="Price rows moved (duplicates dropped).")
    symbols: int = Field(description="Symbol mappings moved.")


class MergeInstrumentIn(ApiModel):
    target_instrument_id: uuid.UUID


class MergeResultOut(ApiModel):
    merged: MergePreviewOut


class ConversionIn(ApiModel):
    """Convert all holdings of one instrument into another at a ratio on a date."""

    source_instrument_id: uuid.UUID
    target_instrument_id: uuid.UUID
    effective_date: date
    ratio_to: int = Field(ge=1, description="New units per `ratio_from` old units.")
    ratio_from: int = Field(ge=1, description="Old units being converted.")

    @model_validator(mode="after")
    def _check(self) -> ConversionIn:
        if self.source_instrument_id == self.target_instrument_id:
            raise ValueError("source and target must differ")
        return self


class ConversionOut(ApiModel):
    transactions: list[TransactionOut] = Field(
        description="Linked conversion_out / conversion_in pairs."
    )


# --- manual valuations --------------------------------------------------------------------


class ValuationOut(ApiModel):
    id: uuid.UUID
    account_id: uuid.UUID
    valuation_date: date
    value: DecimalStr
    note: str | None


class ValuationIn(ApiModel):
    valuation_date: date
    value: DecimalStr
    note: Note | None = None


# --- holdings -----------------------------------------------------------------------------


class HoldingOut(ApiModel):
    instrument_id: uuid.UUID
    quantity: DecimalOut
    currency: str = Field(description="Instrument quote currency.")
    price: DecimalOut | None
    price_date: date | None
    price_is_trade: bool = Field(
        default=False,
        description="`price` is the last trade price, because there's no market close yet.",
    )
    value: DecimalOut | None = Field(description="In the instrument's currency.")
    value_base: DecimalOut | None = Field(description="In the household base currency.")
    book_cost_base: DecimalOut = Field(description="Average-cost pool, in the base currency.")


class CashBalanceOut(ApiModel):
    currency: str
    amount: DecimalOut
    amount_base: DecimalOut | None


class JobRunOut(ApiModel):
    id: uuid.UUID
    task: str = Field(examples=["fx", "prices", "revalue"])
    status: JobStatus
    started_at: datetime
    finished_at: datetime | None
    stats: dict[str, int]
    error: str | None


class TransactionPage(ApiModel):
    items: list[TransactionOut]
    total: int


class AccountSummaryOut(ApiModel):
    account_id: uuid.UUID
    value_base: DecimalOut | None = Field(description="null when the account has no data yet")
    estimated: bool = Field(description="Some value used a trade price, book cost or no FX.")


class PortfolioSummaryOut(ApiModel):
    as_of: date
    base_currency: str
    total_base: DecimalOut
    estimated: bool
    accounts: list[AccountSummaryOut]
    valuations_updated_at: datetime | None = Field(
        description="When the materialised daily valuations were last rebuilt."
    )


class SeriesPointOut(ApiModel):
    day: date
    value: DecimalOut
    net_contributions: DecimalOut


class PortfolioSeriesOut(ApiModel):
    base_currency: str
    points: list[SeriesPointOut]


class PeriodReturnOut(ApiModel):
    period: Period
    start: date = Field(description="First day of the period.")
    end: date = Field(description="Last day with valuations.")
    start_value: DecimalOut = Field(description="Value at the end of the day before `start`.")
    end_value: DecimalOut
    net_flows: DecimalOut = Field(description="Money and units in minus out over the period.")
    gain: DecimalOut = Field(description="end_value - start_value - net_flows.")
    twr: DecimalOut | None = Field(
        description="Time-weighted return (0.05 = 5 %); null if nothing was invested."
    )
    mwr: DecimalOut | None = Field(
        description="Money-weighted return (XIRR); null if it has no solution."
    )
    annualised: bool = Field(
        description="Rates are per year (periods over a year) or for the whole period."
    )
    estimated: bool = Field(description="Some daily value in the period used a fallback.")


class PortfolioReturnsOut(ApiModel):
    base_currency: str
    periods: list[PeriodReturnOut] = Field(
        description="Standard periods the history covers, in ytd, 1y, 3y, 5y, all order."
    )


class AllocationSliceOut(ApiModel):
    key: str = Field(
        description=(
            "asset_class: an AssetClass or 'unclassified'; wrapper: a Wrapper; owner: a person id "
            "or 'joint'; provider: a provider id or 'none'; currency: a currency code (GBX counts "
            "as GBP)."
        )
    )
    value_base: DecimalOut
    share: DecimalOut | None = Field(description="Fraction of the total; null if it isn't > 0.")


class PortfolioAllocationOut(ApiModel):
    as_of: date
    base_currency: str
    total_base: DecimalOut
    estimated: bool = Field(description="Some value used a trade price, book cost or no FX.")
    guessed_base: DecimalOut = Field(
        description="Value in instruments whose asset-class split was guessed (ADR 0009)."
    )
    property_excluded_base: DecimalOut = Field(
        description="Value of property accounts left out (include_property=false)."
    )
    asset_class: list[AllocationSliceOut]
    wrapper: list[AllocationSliceOut]
    owner: list[AllocationSliceOut]
    provider: list[AllocationSliceOut]
    currency: list[AllocationSliceOut]


class HoldingAccountOut(ApiModel):
    account_id: uuid.UUID
    quantity: DecimalOut
    value_base: DecimalOut


class MergedHoldingOut(ApiModel):
    instrument_id: uuid.UUID
    name: str
    isin: str | None
    currency: str
    quantity: DecimalOut
    price: DecimalOut | None = Field(
        description="null when the value fell back to book cost (no price or no exchange rate)."
    )
    price_date: date | None
    value_base: DecimalOut = Field(
        description="Book cost when there's no price or exchange rate (estimated)."
    )
    book_cost_base: DecimalOut | None = Field(
        description="null when a buy's cost couldn't be converted (no exchange rate)."
    )
    gain_base: DecimalOut | None = Field(
        description="null when valued at book cost or the book cost isn't known."
    )
    estimated: bool
    allocation_guessed: bool
    accounts: list[HoldingAccountOut]


class MergedCashOut(ApiModel):
    currency: str
    amount: DecimalOut
    amount_base: DecimalOut | None = Field(description="null without an exchange rate.")
    account_ids: list[uuid.UUID]


class ManualHoldingOut(ApiModel):
    account_id: uuid.UUID
    value_base: DecimalOut | None = Field(description="null without an exchange rate.")
    valuation_date: date
    asset_class: str = Field(description="cash, property or 'unclassified'.")


class MergedHoldingsOut(ApiModel):
    as_of: date
    base_currency: str
    total_base: DecimalOut
    estimated: bool
    holdings: list[MergedHoldingOut]
    cash: list[MergedCashOut]
    manual: list[ManualHoldingOut]


class IncomeMonthOut(ApiModel):
    month: date = Field(description="First day of the month.")
    dividends: DecimalOut
    interest: DecimalOut
    total: DecimalOut


class PortfolioIncomeOut(ApiModel):
    as_of: date
    base_currency: str
    months: list[IncomeMonthOut] = Field(
        description="The last 12 full months, then the current month to date; oldest first."
    )
    trailing_12m_dividends: DecimalOut = Field(description="Over the 12 full months.")
    trailing_12m_interest: DecimalOut
    trailing_12m_total: DecimalOut
    unconverted: int = Field(
        description="Income transactions left out: no exchange rate on or before their date."
    )


class CashBalanceIn(ApiModel):
    """The account's actual cash balance in `currency` at the end of `balance_date`."""

    balance_date: date
    balance: DecimalStr
    currency: CurrencyCode | None = Field(default=None, description="Defaults to the account's.")
    description: Note | None = None


class CashBalanceResultOut(ApiModel):
    previous: DecimalOut = Field(
        description="Cash fireplan had for that day (0 when cash wasn't tracked yet)."
    )
    adjustment: TransactionOut | None = Field(
        description="The cash_adjustment added; null when the balance already matched."
    )


class AccountHoldingsOut(ApiModel):
    account_id: uuid.UUID
    as_of: date
    base_currency: str
    holdings: list[HoldingOut]
    cash: list[CashBalanceOut]
    cash_tracked_from: date | None = Field(
        description="First day the account's cash is tracked; null = cash isn't tracked "
        "(buys count as money in, sales as money out). See ADR 0008."
    )
    total_base: DecimalOut | None = Field(description="null if some value can't be converted.")
    missing: list[str] = Field(description="Why total_base is incomplete (missing prices/FX).")
