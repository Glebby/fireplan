"""Ledger rules (ADR 0006): sign conventions, validation and dedupe hashes.

Every transaction is signed: `quantity` is the change in units held, `amount` the change in cash.

| type             | instrument | quantity | amount          |
|------------------|------------|----------|-----------------|
| buy              | required   | > 0      | <= 0            |
| sell             | required   | < 0      | >= 0            |
| dividend         | optional   | -        | > 0             |
| interest         | -          | -        | != 0            |
| fee              | optional   | -        | < 0             |
| deposit          | -          | -        | > 0             |
| withdrawal       | -          | -        | < 0             |
| fx               | -          | -        | != 0 (two legs) |
| transfer_in      | cash: -, amount > 0;  units: required, quantity > 0, amount = 0 |
| transfer_out     | cash: -, amount < 0;  units: required, quantity < 0, amount = 0 |
| opening_position | cash: -, amount != 0; units: required, quantity > 0, amount = 0 |
| split            | required   | != 0     | = 0             |
| conversion_out   | required   | < 0      | = 0             |
| conversion_in    | required   | > 0      | = 0 (book_cost) |
| cash_adjustment  | -          | -        | any (may be 0)  |

Cash tracking (ADR 0008): an account tracks cash from the date of its first cash event
(`CASH_EVENT_TYPES` without units). Before that, its cash isn't known, so each cash amount counts
as money entering or leaving the account (a buy is a contribution, a sale a withdrawal) and the
account's value is its holdings alone.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fireplan.models import TransactionType as T
from fireplan.schemas.types import format_decimal

ZERO = Decimal(0)

# External flows: money or units entering/leaving the portfolio (contributions).
EXTERNAL_FLOW_TYPES = frozenset(
    {
        T.DEPOSIT,
        T.WITHDRAWAL,
        T.TRANSFER_IN,
        T.TRANSFER_OUT,
        T.OPENING_POSITION,
        T.CASH_ADJUSTMENT,
    }
)
# Cash movements that show the account's cash is known (when they carry no instrument).
CASH_EVENT_TYPES = EXTERNAL_FLOW_TYPES


def is_cash_event(tx_type: T, instrument_id: uuid.UUID | None) -> bool:
    return tx_type in CASH_EVENT_TYPES and instrument_id is None


_UNIT_TYPES = frozenset({T.BUY, T.SELL, T.SPLIT, T.CONVERSION_OUT, T.CONVERSION_IN})
_EITHER_TYPES = frozenset({T.TRANSFER_IN, T.TRANSFER_OUT, T.OPENING_POSITION})
_INSTRUMENT_OPTIONAL = frozenset({T.DIVIDEND, T.FEE})

_FIXED_SIGNS: dict[T, tuple[int, int]] = {
    # type: (quantity sign, amount sign) for normalising unsigned input; 0 = leave as given
    T.BUY: (1, -1),
    T.SELL: (-1, 1),
    T.DIVIDEND: (0, 1),
    T.FEE: (0, -1),
    T.DEPOSIT: (0, 1),
    T.WITHDRAWAL: (0, -1),
    T.TRANSFER_IN: (1, 1),
    T.TRANSFER_OUT: (-1, -1),
    T.OPENING_POSITION: (1, 0),
    T.CONVERSION_OUT: (-1, 0),
    T.CONVERSION_IN: (1, 0),
}


@dataclass(frozen=True)
class LedgerEntry:
    type: T
    instrument_id: uuid.UUID | None
    quantity: Decimal | None
    amount: Decimal
    book_cost: Decimal | None = None


def _signed(value: Decimal | None, sign: int) -> Decimal | None:
    if value is None or sign == 0:
        return value
    return abs(value) * sign


def normalise_signs(
    tx_type: T, quantity: Decimal | None, amount: Decimal
) -> tuple[Decimal | None, Decimal]:
    """Apply the conventional signs to unsigned input (e.g. broker CSVs listing a buy as +100)."""
    q_sign, a_sign = _FIXED_SIGNS.get(tx_type, (0, 0))
    signed_amount = _signed(amount, a_sign)
    assert signed_amount is not None
    return _signed(quantity, q_sign), signed_amount


def validate(entry: LedgerEntry) -> str | None:
    """Returns a human-readable error, or None if the entry is consistent."""
    t, inst, amount = entry.type, entry.instrument_id, entry.amount
    qty = entry.quantity if entry.quantity not in (None, ZERO) else None

    if entry.book_cost is not None:
        if t not in (T.OPENING_POSITION, T.TRANSFER_IN, T.CONVERSION_IN) or inst is None:
            return "book cost applies only to opening positions, transfers and conversions of units"
        if entry.book_cost < 0:
            return "book cost can't be negative"

    if t in _UNIT_TYPES:
        if inst is None or qty is None:
            return f"a {t.value} needs an instrument and a quantity"
        if t is T.BUY and (qty <= 0 or amount > 0):
            return "a buy has a positive quantity and a negative (or zero) amount"
        if t is T.SELL and (qty >= 0 or amount < 0):
            return "a sell has a negative quantity and a positive (or zero) amount"
        if t is T.SPLIT and amount != 0:
            return "a split has no cash amount"
        if t is T.CONVERSION_OUT and (qty >= 0 or amount != 0):
            return "a conversion out has a negative quantity and no cash amount"
        if t is T.CONVERSION_IN and (qty <= 0 or amount != 0):
            return "a conversion in has a positive quantity and no cash amount"
        return None

    if t in _EITHER_TYPES:
        if inst is None:
            if qty is not None:
                return "a quantity needs an instrument"
            if amount == 0:
                return f"a cash {t.value} needs an amount"
            if t is T.TRANSFER_IN and amount < 0:
                return "a transfer in has a positive amount"
            if t is T.TRANSFER_OUT and amount > 0:
                return "a transfer out has a negative amount"
            return None
        if qty is None:
            return f"a {t.value} of units needs a quantity"
        if amount != 0:
            return f"a {t.value} of units has no cash amount"
        if t is T.TRANSFER_OUT and qty > 0:
            return "a transfer out has a negative quantity"
        if t in (T.TRANSFER_IN, T.OPENING_POSITION) and qty < 0:
            return f"a {t.value} has a positive quantity"
        return None

    if t is T.CASH_ADJUSTMENT:
        if inst is not None or qty is not None:
            return "a cash adjustment has no instrument or quantity"
        return None

    # Cash-only types.
    if qty is not None:
        return f"a {t.value} has no quantity"
    if inst is not None and t not in _INSTRUMENT_OPTIONAL:
        return f"a {t.value} has no instrument"
    if amount == 0:
        return f"a {t.value} needs an amount"
    if t is T.DIVIDEND and amount < 0:
        return "a dividend has a positive amount"
    if t is T.FEE and amount > 0:
        return "a fee has a negative amount"
    if t is T.DEPOSIT and amount < 0:
        return "a deposit has a positive amount"
    if t is T.WITHDRAWAL and amount > 0:
        return "a withdrawal has a negative amount"
    return None


def dedupe_hash(
    *,
    account_id: uuid.UUID,
    trade_date: date,
    tx_type: T,
    instrument_id: uuid.UUID | None,
    quantity: Decimal | None,
    amount: Decimal,
    currency: str,
) -> str:
    """Stable content hash (spec 4: account, date, type, instrument, quantity, amount)."""
    parts = [
        str(account_id),
        trade_date.isoformat(),
        tx_type.value,
        str(instrument_id or ""),
        format_decimal(quantity) if quantity not in (None, ZERO) else "",
        format_decimal(amount),
        currency,
    ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()
