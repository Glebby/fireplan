"""Currency conversion from ECB reference rates (1 EUR = per_eur units of a currency).

GBX (pence) is its own currency code (ADR 0002) and converts as GBP / 100.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from fireplan.models import FxRate
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

EUR = "EUR"
_SUBUNITS = {"GBX": ("GBP", Decimal(100))}


def _major(currency: str) -> tuple[str, Decimal]:
    """GBX -> (GBP, 100): amount in GBX / 100 = amount in GBP."""
    return _SUBUNITS.get(currency, (currency, Decimal(1)))


def needed_currencies(currencies: Iterable[str]) -> set[str]:
    """ECB series needed to convert between `currencies` (EUR needs none)."""
    return {_major(c)[0] for c in currencies} - {EUR}


class FxTable:
    def __init__(self, series: dict[str, list[tuple[date, Decimal]]]) -> None:
        # currency -> ascending (date, per_eur)
        self._dates = {c: [d for d, _ in rows] for c, rows in series.items()}
        self._rates = {c: [r for _, r in rows] for c, rows in series.items()}

    def _per_eur(self, currency: str, on: date) -> Decimal | None:
        if currency == EUR:
            return Decimal(1)
        dates = self._dates.get(currency)
        if not dates:
            return None
        i = bisect.bisect_right(dates, on) - 1
        if i < 0:
            return None
        return self._rates[currency][i]

    def rate(self, from_ccy: str, to_ccy: str, on: date) -> Decimal | None:
        """Units of `to_ccy` per unit of `from_ccy`, using the latest rate on or before `on`."""
        if from_ccy == to_ccy:
            return Decimal(1)
        from_major, from_div = _major(from_ccy)
        to_major, to_div = _major(to_ccy)
        if from_major == to_major:
            return to_div / from_div
        src = self._per_eur(from_major, on)
        dst = self._per_eur(to_major, on)
        if src is None or dst is None or src == 0:
            return None
        return dst / src * to_div / from_div

    def convert(self, amount: Decimal, from_ccy: str, to_ccy: str, on: date) -> Decimal | None:
        rate = self.rate(from_ccy, to_ccy, on)
        return None if rate is None else amount * rate


async def load_fx(
    db: AsyncSession, currencies: Iterable[str], until: date | None = None
) -> FxTable:
    wanted = needed_currencies(currencies)
    if not wanted:
        return FxTable({})
    stmt = (
        select(FxRate.currency, FxRate.rate_date, FxRate.per_eur)
        .where(FxRate.currency.in_(wanted))
        .order_by(FxRate.currency, FxRate.rate_date)
    )
    if until:
        stmt = stmt.where(FxRate.rate_date <= until)
    series: dict[str, list[tuple[date, Decimal]]] = {}
    for currency, rate_date, per_eur in (await db.execute(stmt)).all():
        series.setdefault(currency, []).append((rate_date, per_eur))
    return FxTable(series)
