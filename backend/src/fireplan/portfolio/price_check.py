"""Does a mapping look wrong? Compare the prices of the rows mapped from one name (or symbol)
with the instrument's market closes or, failing those, its other trade prices.

A fund mapped to the wrong instrument usually trades at a very different price (a £6 fund
mapped to a £66 one), while the same fund's price rarely moves 2.5x between trades.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median

FACTOR = Decimal("2.5")


@dataclass(frozen=True)
class Mismatch:
    key: str
    instrument_id: uuid.UUID
    typical: Decimal  # the key's typical price, in the instrument's currency
    reference: Decimal  # the instrument's
    against: str  # "market" | "trades" | "names"


def _off(ratio: Decimal) -> bool:
    return ratio > FACTOR or ratio * FACTOR < 1


def mismatches(
    observed: Mapping[str, tuple[uuid.UUID, Sequence[tuple[date, Decimal]]]],
    *,
    market_close: Callable[[uuid.UUID, date], Decimal | None],
    trade_prices: Mapping[uuid.UUID, Sequence[Decimal]],
) -> list[Mismatch]:
    """`observed`: key -> (instrument, [(date, price in the instrument's currency)]).
    `trade_prices`: prices of the instrument's transactions already in the ledger."""
    out: list[Mismatch] = []
    for key, (iid, points) in observed.items():
        prices = [p for _, p in points if p > 0]
        if not prices:
            continue
        pairs = [(p, m) for d, p in points if p > 0 and (m := market_close(iid, d))]
        if pairs:
            ratio = Decimal(median(p / m for p, m in pairs))
            if _off(ratio):
                out.append(
                    Mismatch(
                        key,
                        iid,
                        Decimal(median(p for p, _ in pairs)),
                        Decimal(median(m for _, m in pairs)),
                        "market",
                    )
                )
            continue
        reference = [p for p in trade_prices.get(iid, ()) if p > 0]
        against = "trades"
        if not reference:
            against = "names"
            reference = [
                p
                for other, (other_iid, other_points) in observed.items()
                if other != key and other_iid == iid
                for _, p in other_points
                if p > 0
            ]
        if not reference:
            continue
        typical, ref = Decimal(median(prices)), Decimal(median(reference))
        if _off(typical / ref):
            out.append(Mismatch(key, iid, typical, ref, against))
    return out
