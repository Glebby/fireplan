"""Today's allocation breakdowns and holdings merged across accounts (dashboard, ADR 0011).

Values are live from the ledger in the base currency, like `/portfolio/summary`:
- ledger accounts: each position at its latest price (book cost when there's none, flagged
  estimated), split across asset classes by the instrument's allocation weights (instruments
  without one count as "other", as in the planner); cash by currency counts as cash.
- manual accounts have no holdings: cash accounts count as cash, property as property, and every
  other manual account as "unclassified" (not broken down).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from fireplan.models import Account, AccountKind, AssetClass, Wrapper
from fireplan.portfolio.holdings import manual_value_on, replay
from fireplan.portfolio.service import HouseholdLedger

ZERO = Decimal(0)
_QUANTUM = Decimal("0.000001")
UNCLASSIFIED = "unclassified"
JOINT = "joint"
NO_PROVIDER = "none"

# Pence are sterling exposure.
_EXPOSURE_CURRENCY = {"GBX": "GBP"}


def exposure_currency(currency: str) -> str:
    return _EXPOSURE_CURRENCY.get(currency, currency)


@dataclass(frozen=True)
class Position:
    instrument_id: uuid.UUID
    quantity: Decimal
    price: Decimal | None
    price_date: date | None
    value_base: Decimal  # book cost when there's no price
    book_cost_base: Decimal
    priced: bool
    estimated: bool
    cost_known: bool = True  # False if a buy's cost couldn't be converted (counted as 0)


@dataclass(frozen=True)
class Cash:
    currency: str
    amount: Decimal
    amount_base: Decimal | None


@dataclass
class AccountToday:
    account: Account
    positions: list[Position] = field(default_factory=list)
    cash: list[Cash] = field(default_factory=list)
    # Manual accounts: the latest valuation in base currency and its date.
    manual_value: Decimal | None = None
    manual_date: date | None = None
    estimated: bool = False


def account_today(ledger: HouseholdLedger, account: Account, on: date) -> AccountToday:
    out = AccountToday(account)
    valuer = ledger.valuer
    if account.kind is AccountKind.MANUAL:
        latest = manual_value_on(ledger.valuations[account.id], on)
        if latest is not None:
            out.manual_date = latest[0]
            out.manual_value = valuer.to_base(latest[1], account.currency, on)
            out.estimated = out.manual_value is None
        return out
    rows = ledger.transactions[account.id]
    if not rows:
        return out
    state = replay(rows, valuer, until=on)
    # Only gaps that affect today's value count as estimated, as in `value_state` (a missing
    # rate for an old contribution or buy cost doesn't).
    for iid, pos in state.positions.items():
        if not pos.quantity:
            continue
        quote = valuer.prices.quote(iid, on)
        value, est = valuer.units_value(iid, pos.quantity, on)
        priced = value is not None
        if value is None:
            value, est = pos.cost_base, True
        out.estimated = out.estimated or est
        out.positions.append(
            Position(
                instrument_id=iid,
                quantity=pos.quantity,
                # Valued at book cost (no price, or no exchange rate): the price doesn't explain
                # the value, so it isn't shown.
                price=quote.price if quote and priced else None,
                price_date=quote.price_date if quote and priced else None,
                value_base=value,
                book_cost_base=pos.cost_base,
                priced=priced,
                estimated=est,
                cost_known=f"cost:{iid}" not in state.missing,
            )
        )
    for currency, amount in sorted(state.cash.items()):
        if not amount:
            continue
        amount_base = valuer.to_base(amount, currency, on)
        out.estimated = out.estimated or amount_base is None
        out.cash.append(Cash(currency, amount, amount_base))
    return out


# --- allocation ---------------------------------------------------------------------------


def manual_asset_class(account: Account) -> str:
    """Manual accounts have no holdings: cash is cash, property is property, the rest isn't
    broken down (user decision, #41)."""
    if account.wrapper is Wrapper.CASH:
        return AssetClass.CASH.value
    if account.wrapper is Wrapper.PROPERTY:
        return AssetClass.PROPERTY.value
    return UNCLASSIFIED


@dataclass(frozen=True)
class Piece:
    """A slice of one account's value: its asset class and currency."""

    asset_class: str
    currency: str
    value: Decimal
    guessed: bool = False


def pieces(ledger: HouseholdLedger, today: AccountToday) -> list[Piece]:
    account = today.account
    if account.kind is AccountKind.MANUAL:
        if today.manual_value is None:
            return []
        return [
            Piece(
                manual_asset_class(account),
                exposure_currency(account.currency),
                today.manual_value,
            )
        ]
    out: list[Piece] = []
    for pos in today.positions:
        instrument = ledger.instruments[pos.instrument_id]
        currency = exposure_currency(instrument.currency)
        guessed = instrument.allocation_guessed
        if instrument.allocation:
            out += [
                Piece(a.asset_class.value, currency, pos.value_base * a.weight, guessed)
                for a in instrument.allocation
            ]
        else:
            out.append(Piece(AssetClass.OTHER.value, currency, pos.value_base, guessed))
    out += [
        Piece(AssetClass.CASH.value, exposure_currency(c.currency), c.amount_base)
        for c in today.cash
        if c.amount_base is not None
    ]
    return out


GROUPINGS = ("asset_class", "wrapper", "owner", "provider", "currency")


@dataclass(frozen=True)
class Slice:
    key: str
    value: Decimal
    share: Decimal | None  # of the total; None when the total isn't positive


@dataclass(frozen=True)
class Allocation:
    total: Decimal
    estimated: bool
    guessed: Decimal  # value in instruments whose asset-class split was guessed
    property_excluded: Decimal  # property left out (include_property=False)
    groups: dict[str, list[Slice]]


def _slices(values: dict[str, Decimal], total: Decimal) -> list[Slice]:
    items = sorted(values.items(), key=lambda kv: (-kv[1], kv[0]))
    # Slices that round to 0 at the API's 6 places (FX dust) are dropped, not shown as 0.
    return [
        Slice(key, value, value / total if total > 0 else None)
        for key, value in items
        if value.quantize(_QUANTUM) != 0
    ]


def allocation(
    ledger: HouseholdLedger, accounts_today: Iterable[AccountToday], *, include_property: bool
) -> Allocation:
    sums: dict[str, dict[str, Decimal]] = {g: defaultdict(Decimal) for g in GROUPINGS}
    total = guessed = property_excluded = ZERO
    estimated = False
    for today in accounts_today:
        account = today.account
        account_pieces = pieces(ledger, today)
        if account.wrapper is Wrapper.PROPERTY and not include_property:
            property_excluded += sum((p.value for p in account_pieces), ZERO)
            continue
        estimated = estimated or today.estimated
        owner = str(account.owner_person_id) if account.owner_person_id else JOINT
        provider = str(account.provider_id) if account.provider_id else NO_PROVIDER
        for p in account_pieces:
            total += p.value
            if p.guessed:
                guessed += p.value
            sums["asset_class"][p.asset_class] += p.value
            sums["wrapper"][account.wrapper.value] += p.value
            sums["owner"][owner] += p.value
            sums["provider"][provider] += p.value
            sums["currency"][p.currency] += p.value
    return Allocation(
        total=total,
        estimated=estimated,
        guessed=guessed,
        property_excluded=property_excluded,
        groups={g: _slices(sums[g], total) for g in GROUPINGS},
    )


# --- merged holdings ----------------------------------------------------------------------


@dataclass
class MergedHolding:
    instrument_id: uuid.UUID
    quantity: Decimal = ZERO
    price: Decimal | None = None
    price_date: date | None = None
    value_base: Decimal = ZERO
    book_cost_base: Decimal = ZERO
    estimated: bool = False
    priced: bool = True  # False if any account's units were valued at book cost
    cost_known: bool = True  # False if any account's book cost is incomplete
    # (account id, quantity, value in base currency)
    accounts: list[tuple[uuid.UUID, Decimal, Decimal]] = field(default_factory=list)


@dataclass
class MergedCash:
    currency: str
    amount: Decimal = ZERO
    amount_base: Decimal | None = ZERO
    account_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass(frozen=True)
class ManualHolding:
    account_id: uuid.UUID
    value_base: Decimal | None
    valuation_date: date | None
    asset_class: str


@dataclass(frozen=True)
class MergedHoldings:
    holdings: list[MergedHolding]
    cash: list[MergedCash]
    manual: list[ManualHolding]
    total: Decimal
    estimated: bool


def merged_holdings(accounts_today: Sequence[AccountToday]) -> MergedHoldings:
    by_instrument: dict[uuid.UUID, MergedHolding] = {}
    by_currency: dict[str, MergedCash] = {}
    manual: list[ManualHolding] = []
    estimated = False
    for today in accounts_today:
        account = today.account
        estimated = estimated or today.estimated
        if account.kind is AccountKind.MANUAL:
            if today.manual_date is None:
                continue
            manual.append(
                ManualHolding(
                    account.id, today.manual_value, today.manual_date, manual_asset_class(account)
                )
            )
            continue
        for pos in today.positions:
            row = by_instrument.setdefault(pos.instrument_id, MergedHolding(pos.instrument_id))
            row.quantity += pos.quantity
            row.value_base += pos.value_base
            row.book_cost_base += pos.book_cost_base
            row.estimated = row.estimated or pos.estimated
            row.priced = row.priced and pos.priced
            row.cost_known = row.cost_known and pos.cost_known
            # The price is the instrument's (one price book), so it's the same in every account.
            if row.price is None and pos.price is not None:
                row.price, row.price_date = pos.price, pos.price_date
            row.accounts.append((account.id, pos.quantity, pos.value_base))
        for c in today.cash:
            cash = by_currency.setdefault(c.currency, MergedCash(c.currency))
            cash.amount += c.amount
            cash.amount_base = (
                None
                if cash.amount_base is None or c.amount_base is None
                else cash.amount_base + c.amount_base
            )
            cash.account_ids.append(account.id)
    holdings = sorted(by_instrument.values(), key=lambda h: -h.value_base)
    cash_rows = sorted(by_currency.values(), key=lambda c: c.currency)
    manual.sort(key=lambda m: -(m.value_base or ZERO))
    total = (
        sum((h.value_base for h in holdings), ZERO)
        + sum((c.amount_base or ZERO for c in cash_rows), ZERO)
        + sum((m.value_base or ZERO for m in manual), ZERO)
    )
    return MergedHoldings(holdings, cash_rows, manual, total, estimated)
