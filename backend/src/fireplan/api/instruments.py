"""Instruments (ISIN, symbols, asset-class split), the built-in catalogue, and prices."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.exc import IntegrityError

from fireplan.auth.deps import CurrentUserDep
from fireplan.db import DbSession
from fireplan.jobs.triggers import RevaluateDep
from fireplan.models import (
    AssetClass,
    Household,
    Instrument,
    InstrumentAllocation,
    InstrumentKind,
    InstrumentSymbol,
    Price,
    PriceSource,
    SymbolSource,
)
from fireplan.portfolio import asset_guess, catalogue, creation, market_data
from fireplan.portfolio import lookup as lk
from fireplan.repositories.portfolio import (
    InstrumentLookupsRepository,
    InstrumentsRepository,
    PricesRepository,
)
from fireplan.schemas import (
    AllocationIn,
    AllocationOut,
    CatalogueEntryOut,
    InstrumentCreate,
    InstrumentLookupOut,
    InstrumentOut,
    InstrumentUpdate,
    LookupHitOut,
    OnlineRef,
    PriceIn,
    PriceOut,
    SymbolIn,
)

router = APIRouter(tags=["instruments"])

_NOT_FOUND: dict[int | str, dict[str, Any]] = {404: {"description": "Instrument not found"}}
_CONFLICT = "An instrument with this ISIN and currency, or one of these symbols, already exists"
LOOKUP_DISABLED = "Online instrument lookups are turned off in Settings"


async def get_lookup(request: Request, user: CurrentUserDep, db: DbSession) -> lk.Lookup:
    """Online instrument lookup for the caller's household (ADR 0009)."""
    household = await db.get_one(Household, user.household_id)
    key = request.app.state.settings.eodhd_api_key
    return lk.Lookup(
        request.app.state.http,
        InstrumentLookupsRepository(db, user.household_id),
        enabled=household.instrument_lookup_enabled,
        eodhd_api_key=key.get_secret_value() if key else None,
    )


LookupDep = Annotated[lk.Lookup, Depends(get_lookup)]


def get_http(request: Request) -> httpx.AsyncClient:
    """The app's client for outbound calls made while serving a request (5 s timeout)."""
    http: httpx.AsyncClient = request.app.state.http
    return http


HttpDep = Annotated[httpx.AsyncClient, Depends(get_http)]


async def price_new(
    db: DbSession, http: httpx.AsyncClient, household_id: uuid.UUID, instruments: list[Instrument]
) -> None:
    """Recent closes for just-created Yahoo-priced instruments (best effort), committed."""
    if await market_data.prime_prices(db, http, household_id, instruments, date.today()):
        await db.commit()


async def online_hit(lookup: lk.Lookup, ref: OnlineRef) -> lk.Hit:
    """The cached search result `ref` points at, with its quote currency resolved."""
    if not lookup.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, LOOKUP_DISABLED)
    hit = await lookup.find(ref.provider, ref.symbol)
    if hit is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "That search result has expired; search again"
        )
    return await lookup.with_currency(hit)


def hit_out(hit: lk.Hit) -> LookupHitOut:
    return LookupHitOut(
        provider=hit.provider,
        symbol=hit.symbol,
        ticker=hit.ticker,
        exchange=hit.exchange,
        name=hit.name,
        kind=hit.kind,
        currency=hit.currency,
        isin=hit.isin,
        allocation=[
            AllocationOut(asset_class=c, weight=w)
            for c, w in asset_guess.guess(hit.name, hit.kind).items()
        ],
    )


async def get_instrument_or_404(
    repo: InstrumentsRepository, instrument_id: uuid.UUID
) -> Instrument:
    instrument = await repo.get(instrument_id)
    if instrument is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Instrument not found")
    return instrument


def _entry_out(entry: catalogue.CatalogueEntry) -> CatalogueEntryOut:
    return CatalogueEntryOut(
        ticker=entry.ticker,
        name=entry.name,
        isin=entry.isin,
        kind=entry.kind,
        currency=entry.currency,
        yahoo_symbol=entry.yahoo_symbol,
        allocation=[AllocationOut(asset_class=c, weight=w) for c, w in entry.allocation.items()],
    )


def _symbols(household_id: uuid.UUID, items: list[SymbolIn]) -> list[InstrumentSymbol]:
    return [
        InstrumentSymbol(household_id=household_id, source=s.source, symbol=s.symbol) for s in items
    ]


def _allocation(items: dict[AssetClass, Decimal]) -> list[InstrumentAllocation]:
    return [InstrumentAllocation(asset_class=c, weight=w) for c, w in items.items()]


def _alloc_dict(items: list[AllocationIn]) -> dict[AssetClass, Decimal]:
    return {a.asset_class: a.weight for a in items}


def _default_price_source(symbols: list[SymbolIn]) -> PriceSource:
    sources = {s.source for s in symbols}
    if SymbolSource.YAHOO in sources:
        return PriceSource.YAHOO
    if SymbolSource.EODHD in sources:
        return PriceSource.EODHD
    return PriceSource.MANUAL


@router.get("/catalogue/instruments")
async def search_catalogue(
    _: CurrentUserDep, q: str | None = Query(default=None, max_length=60)
) -> list[CatalogueEntryOut]:
    """Built-in list of common UK-investor ETFs and funds (seed defaults)."""
    return [_entry_out(e) for e in catalogue.search(q)]


@router.get("/instruments")
async def list_instruments(user: CurrentUserDep, db: DbSession) -> list[InstrumentOut]:
    instruments = await InstrumentsRepository(db, user.household_id).list()
    return [InstrumentOut.model_validate(i) for i in instruments]


@router.get("/instruments/lookup", responses={409: {"description": LOOKUP_DISABLED}})
async def lookup_instruments(
    lookup: LookupDep, db: DbSession, q: str = Query(min_length=2, max_length=100)
) -> InstrumentLookupOut:
    """Searches online (EODHD first when configured, else Yahoo) for a name, ticker or ISIN.
    Results are cached per household for 30 days. Only the query is sent."""
    if not lookup.enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, LOOKUP_DISABLED)
    query = lk.text_query(q)
    hits = lk.rank(await lookup.search(query))
    await db.commit()
    return InstrumentLookupOut(query=query, hits=[hit_out(h) for h in hits])


async def _create_online(
    ref: OnlineRef, lookup: lk.Lookup, user: CurrentUserDep, db: DbSession
) -> Instrument:
    hit = await online_hit(lookup, ref)
    try:
        instrument, created = await creation.from_hit(
            InstrumentsRepository(db, user.household_id), hit
        )
        if not created:
            raise HTTPException(status.HTTP_409_CONFLICT, _CONFLICT)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _CONFLICT) from exc
    return instrument


@router.post("/instruments", status_code=status.HTTP_201_CREATED, responses={409: {}, 422: {}})
async def create_instrument(
    body: InstrumentCreate,
    user: CurrentUserDep,
    db: DbSession,
    lookup: LookupDep,
    http: HttpDep,
) -> InstrumentOut:
    """Adds an instrument (catalogue line, online search result or custom). A Yahoo-priced one
    gets its recent closes straight away (best effort; the next refresh adds the history)."""
    instrument = await _add_instrument(body, user, db, lookup)
    out = InstrumentOut.model_validate(instrument)
    await price_new(db, http, user.household_id, [instrument])
    return out


async def _add_instrument(
    body: InstrumentCreate, user: CurrentUserDep, db: DbSession, lookup: lk.Lookup
) -> Instrument:
    if body.online is not None:
        return await _create_online(body.online, lookup, user, db)
    entry = catalogue.find(ticker=body.catalogue_ticker, isin=body.isin)
    if body.catalogue_ticker and entry is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown catalogue ticker")
    # A catalogue line in another currency than requested is not the same instrument.
    if entry and body.currency and body.currency != entry.currency and not body.catalogue_ticker:
        entry = None

    name = body.name or (entry.name if entry else None)
    currency = body.currency or (entry.currency if entry else None)
    if not name or not currency:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Name and currency are required for instruments not in the catalogue",
        )

    symbols = body.symbols
    if symbols is None:
        symbols = (
            [SymbolIn(source=SymbolSource.YAHOO, symbol=entry.yahoo_symbol)]
            if entry and entry.yahoo_symbol
            else []
        )
    allocation = (
        _alloc_dict(body.allocation)
        if body.allocation is not None
        else entry.allocation
        if entry
        else {AssetClass.OTHER: Decimal(1)}
    )

    instrument = Instrument(
        name=name,
        isin=body.isin or (entry.isin if entry else None),
        kind=body.kind or (entry.kind if entry else InstrumentKind.OTHER),
        currency=currency,
        price_source=body.price_source or _default_price_source(symbols),
        coupon_rate=body.coupon_rate,
        maturity_date=body.maturity_date,
        symbols=_symbols(user.household_id, symbols),
        allocation=_allocation(allocation),
    )
    try:
        await InstrumentsRepository(db, user.household_id).add(instrument)
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _CONFLICT) from exc
    return instrument


@router.get("/instruments/{instrument_id}", responses=_NOT_FOUND)
async def get_instrument(
    instrument_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> InstrumentOut:
    repo = InstrumentsRepository(db, user.household_id)
    return InstrumentOut.model_validate(await get_instrument_or_404(repo, instrument_id))


@router.patch("/instruments/{instrument_id}", responses={**_NOT_FOUND, 409: {}})
async def update_instrument(
    instrument_id: uuid.UUID,
    body: InstrumentUpdate,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> InstrumentOut:
    repo = InstrumentsRepository(db, user.household_id)
    instrument = await get_instrument_or_404(repo, instrument_id)
    changes = body.model_dump(exclude_unset=True)

    if body.symbols is not None:
        changes.pop("symbols")
        instrument.symbols.clear()
        await db.flush()  # delete old rows before inserting (unique constraint)
        instrument.symbols.extend(_symbols(user.household_id, body.symbols))
    if body.allocation is not None:
        changes.pop("allocation")
        instrument.allocation.clear()
        await db.flush()
        instrument.allocation.extend(_allocation(_alloc_dict(body.allocation)))
        instrument.allocation_guessed = False  # the user has now saved a split

    nullable = {"isin", "coupon_rate", "maturity_date"}
    for field, value in changes.items():
        if value is None and field not in nullable:
            continue
        setattr(instrument, field, value)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, _CONFLICT) from exc
    await db.refresh(instrument)
    if "currency" in changes:
        await revalue(user.household_id)
    return InstrumentOut.model_validate(instrument)


@router.delete(
    "/instruments/{instrument_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={**_NOT_FOUND, 409: {}},
)
async def delete_instrument(
    instrument_id: uuid.UUID, user: CurrentUserDep, db: DbSession
) -> Response:
    repo = InstrumentsRepository(db, user.household_id)
    instrument = await get_instrument_or_404(repo, instrument_id)
    if await repo.is_used(instrument.id):
        raise HTTPException(status.HTTP_409_CONFLICT, "The instrument has transactions")
    await repo.delete(instrument)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- prices -------------------------------------------------------------------------------


@router.get("/instruments/{instrument_id}/prices", responses=_NOT_FOUND)
async def list_prices(
    instrument_id: uuid.UUID,
    user: CurrentUserDep,
    db: DbSession,
    since: date | None = None,
    limit: int = Query(default=100, ge=1, le=5000),
) -> list[PriceOut]:
    await get_instrument_or_404(InstrumentsRepository(db, user.household_id), instrument_id)
    prices = await PricesRepository(db, user.household_id).list_for_instrument(
        instrument_id, since=since, limit=limit
    )
    return [PriceOut.model_validate(p) for p in prices]


@router.put("/instruments/{instrument_id}/prices", responses=_NOT_FOUND)
async def put_price(
    instrument_id: uuid.UUID,
    body: PriceIn,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> PriceOut:
    """Set a manual price for a date (manual prices are never overwritten by providers)."""
    await get_instrument_or_404(InstrumentsRepository(db, user.household_id), instrument_id)
    repo = PricesRepository(db, user.household_id)
    price = await repo.get(instrument_id, body.price_date)
    if price is None:
        price = await repo.add(
            Price(
                instrument_id=instrument_id,
                price_date=body.price_date,
                close=body.close,
                source=PriceSource.MANUAL,
            )
        )
    else:
        price.close = body.close
        price.source = PriceSource.MANUAL
    await db.commit()
    await revalue(user.household_id)
    return PriceOut.model_validate(price)


@router.delete(
    "/instruments/{instrument_id}/prices/{price_date}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {}},
)
async def delete_price(
    instrument_id: uuid.UUID,
    price_date: date,
    user: CurrentUserDep,
    db: DbSession,
    revalue: RevaluateDep,
) -> Response:
    repo = PricesRepository(db, user.household_id)
    price = await repo.get(instrument_id, price_date)
    if price is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Price not found")
    await repo.delete(price)
    await db.commit()
    await revalue(user.household_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
