"""Holdings snapshots (a broker's positions and cash on a date): reconcile an account to one.

A snapshot row is `new` when committing it changes the ledger and `duplicate` when fireplan
already agrees. Committing adds, on the snapshot's date:

- units fireplan is missing: an `opening_position` with the broker's proportional book cost;
- units fireplan has too many of: a `transfer_out` of units;
- a cash difference: a `cash_adjustment` (this starts cash tracking, ADR 0008).

Pure: works on loaded ledger rows (`TxRow`) and a `Valuer`.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from fireplan.models import ImportRowStatus, TransactionType
from fireplan.portfolio.holdings import TxRow, Valuer, cash_on, units_on
from fireplan.portfolio.importing import (
    InstrumentIndex,
    PlannedTx,
    Resolution,
    instrument_key,
)
from fireplan.schemas.types import format_decimal

ZERO = Decimal(0)


def plan(
    data: dict[str, Any],
    instrument_id: uuid.UUID | None,
    transactions: Sequence[TxRow],
    valuer: Valuer,
    price: Decimal | None = None,
) -> tuple[PlannedTx | None, str]:
    """(the transaction that makes the ledger match this row, or None; a message). `price`:
    the file's price in the instrument's currency, recorded on a units adjustment."""
    on = date.fromisoformat(data["trade_date"])
    when = on.strftime("%d %b %Y").lstrip("0")
    if data["snapshot"] == "cash":
        currency = data["currency"]
        target = Decimal(data["amount"])
        balance, tracked = cash_on(transactions, valuer, currency, on)
        if tracked and balance == target:
            return None, f"Matches fireplan's {currency} cash"
        known = format_decimal(balance) if tracked else "not tracked"
        return (
            PlannedTx(
                TransactionType.CASH_ADJUSTMENT,
                on,
                None,
                None,
                (target - balance).quantize(Decimal("0.000001")),
                currency,
                description=f"Cash balance set to {format_decimal(target)} {currency} "
                "from a holdings file",
            ),
            f"Sets {currency} cash to {format_decimal(target)} (fireplan: {known})",
        )

    assert instrument_id is not None
    target = Decimal(data["quantity"])
    held = units_on(transactions, instrument_id, on)
    diff = target - held
    if diff == 0:
        return None, f"Matches fireplan: {format_decimal(held)} units"
    description = f"Units set to {format_decimal(target)} from a holdings file"
    if diff > 0:
        book_cost = None
        if data.get("book_cost") and target > 0:
            book_cost = (Decimal(data["book_cost"]) * diff / target).quantize(Decimal("0.01"))
        return (
            PlannedTx(
                TransactionType.OPENING_POSITION,
                on,
                instrument_id,
                diff,
                ZERO,
                data["currency"],
                price=price,
                book_cost=book_cost,
                description=description,
            ),
            f"fireplan has {format_decimal(held)} units on {when}: "
            f"adds {format_decimal(diff)} (opening position)",
        )
    return (
        PlannedTx(
            TransactionType.TRANSFER_OUT,
            on,
            instrument_id,
            diff,
            ZERO,
            data["currency"],
            price=price,
            description=description,
        ),
        f"fireplan has {format_decimal(held)} units on {when}: "
        f"removes {format_decimal(-diff)} (transfer out)",
    )


def resolve(
    parsed: Sequence[tuple[dict[str, Any], str | None]],
    *,
    account_id: uuid.UUID,
    index: InstrumentIndex,
    transactions: Sequence[TxRow],
    valuer: Valuer,
) -> list[Resolution]:
    found = [
        index.find(data) if data.get("snapshot") == "holding" and not error else None
        for data, error in parsed
    ]
    repeated = Counter(i for i in found if i is not None)
    out: list[Resolution] = []
    for (data, error), instrument_id in zip(parsed, found, strict=True):
        if data.get("ignored"):
            out.append(Resolution(ImportRowStatus.IGNORED, str(data["ignored"])))
            continue
        if error:
            out.append(Resolution(ImportRowStatus.ERROR, error))
            continue
        if data["snapshot"] == "holding":
            if instrument_id is None:
                key = instrument_key(data)
                out.append(Resolution(ImportRowStatus.UNMAPPED, f"Unknown instrument {key}"))
                continue
            if repeated[instrument_id] > 1:
                out.append(
                    Resolution(
                        ImportRowStatus.ERROR,
                        "Another row is mapped to the same instrument; check the mappings",
                        instrument_id,
                    )
                )
                continue
        planned, message = plan(data, instrument_id, transactions, valuer)
        if planned is None:
            out.append(Resolution(ImportRowStatus.DUPLICATE, message, instrument_id))
        else:
            out.append(
                Resolution(
                    ImportRowStatus.NEW, message, instrument_id, planned.dedupe_hash(account_id)
                )
            )
    return out
