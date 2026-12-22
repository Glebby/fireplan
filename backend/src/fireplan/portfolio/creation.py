"""Creating household instruments from a catalogue line, an online search result (ADR 0009) or
an import file's description alone. Shared by the instruments and imports APIs."""

from __future__ import annotations

import re
import uuid
from decimal import Decimal

from fireplan.models import (
    AssetClass,
    Instrument,
    InstrumentAllocation,
    InstrumentKind,
    InstrumentSymbol,
    PriceSource,
    SymbolSource,
)
from fireplan.portfolio import asset_guess, catalogue
from fireplan.portfolio.lookup import Hit
from fireplan.repositories.portfolio import InstrumentsRepository


def _allocation(items: dict[AssetClass, Decimal]) -> list[InstrumentAllocation]:
    return [InstrumentAllocation(asset_class=c, weight=w) for c, w in items.items()]


def catalogue_instrument(entry: catalogue.CatalogueEntry, household_id: uuid.UUID) -> Instrument:
    return Instrument(
        name=entry.name,
        isin=entry.isin,
        kind=entry.kind,
        currency=entry.currency,
        price_source=PriceSource.YAHOO if entry.yahoo_symbol else PriceSource.MANUAL,
        symbols=[
            InstrumentSymbol(
                household_id=household_id, source=SymbolSource.YAHOO, symbol=entry.yahoo_symbol
            )
        ]
        if entry.yahoo_symbol
        else [],
        allocation=_allocation(entry.allocation),
        allocation_guessed=False,
    )


def guess_kind(name: str) -> InstrumentKind:
    """Kind from a file's description: ETF when it says so, else other."""
    return (
        InstrumentKind.ETF if re.search(r"\bETF\b", name, re.IGNORECASE) else InstrumentKind.OTHER
    )


def from_file(
    household_id: uuid.UUID,
    *,
    name: str,
    currency: str,
    isin: str | None = None,
    yahoo_symbol: str | None = None,
) -> Instrument:
    """An instrument known only from an import file: named after it, priced from Yahoo when
    the file gives an exchange ticker (else manually), with a guessed asset-class split."""
    name = name[:200]
    kind = guess_kind(name)
    return Instrument(
        name=name,
        isin=isin,
        kind=kind,
        currency=currency,
        price_source=PriceSource.YAHOO if yahoo_symbol else PriceSource.MANUAL,
        symbols=[
            InstrumentSymbol(
                household_id=household_id, source=SymbolSource.YAHOO, symbol=yahoo_symbol
            )
        ]
        if yahoo_symbol
        else [],
        allocation=_allocation(asset_guess.guess(name, kind)),
        allocation_guessed=True,
    )


def catalogue_entry(hit: Hit) -> catalogue.CatalogueEntry | None:
    """The catalogue line for an LSE listing (same ticker, and same ISIN when known)."""
    if not hit.is_lse:
        return None
    entry = catalogue.find(ticker=hit.ticker)
    if entry is None or entry.ticker != hit.ticker.upper():
        return None
    if hit.isin and hit.isin != entry.isin:
        return None
    return entry


async def from_hit(
    repo: InstrumentsRepository, hit: Hit, *, fallback_currency: str = "GBP"
) -> tuple[Instrument, bool]:
    """The household's instrument for an online listing, creating it if needed. Returns it and
    whether it was created. An instrument with the listing's symbol, or its ISIN and currency,
    is reused; a catalogue line supplies its known split. Otherwise the split is guessed.

    Prices come from Yahoo whenever there's a Yahoo symbol (EODHD's LSE hits get one derived
    from the ticker; the EODHD symbol is stored too), else from EODHD (ADR 0009)."""
    for source, symbol in (
        (SymbolSource.YAHOO, hit.yahoo_symbol),
        (SymbolSource.EODHD, hit.eodhd_symbol),
    ):
        if symbol:
            same = await repo.get_by_symbol(source, symbol)
            if same is not None:
                return same, False
    entry = catalogue_entry(hit)
    if entry is not None:
        held = await repo.get_by_isin(entry.isin, entry.currency)
        if held:
            return held[0], False
        return await repo.add(catalogue_instrument(entry, repo.household_id)), True

    currency = hit.currency or fallback_currency
    if hit.isin:
        held = await repo.get_by_isin(hit.isin, currency)
        if held:
            return held[0], False
    symbols = [
        InstrumentSymbol(household_id=repo.household_id, source=source, symbol=symbol)
        for source, symbol in (
            (SymbolSource.YAHOO, hit.yahoo_symbol),
            (SymbolSource.EODHD, hit.eodhd_symbol),
        )
        if symbol
    ]
    price_source = (
        PriceSource.YAHOO
        if hit.yahoo_symbol
        else PriceSource.EODHD
        if hit.eodhd_symbol
        else PriceSource.MANUAL
    )
    instrument = Instrument(
        name=hit.name[:200],
        isin=hit.isin,
        kind=hit.kind,
        currency=currency,
        price_source=price_source,
        symbols=symbols,
        allocation=_allocation(asset_guess.guess(hit.name, hit.kind)),
        allocation_guessed=True,
    )
    return await repo.add(instrument), True
