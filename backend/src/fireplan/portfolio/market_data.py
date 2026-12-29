"""Fetching FX rates (ECB via Frankfurter) and prices (Yahoo, EODHD) into the database.

Never log URLs: EODHD keys travel in the query string. Errors are reduced to a short message.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx
from fireplan.models import (
    Account,
    AccountValuation,
    FxRate,
    Household,
    Instrument,
    Price,
    PriceSource,
    SymbolSource,
    Transaction,
)
from fireplan.portfolio.fx import needed_currencies
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

FRANKFURTER_URL = "https://api.frankfurter.dev/v2/providers/ecb/rates"
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
EODHD_URL = "https://eodhd.com/api/eod/{symbol}"
USER_AGENT = "Mozilla/5.0 (compatible; fireplan)"
FX_LOOKBACK_DAYS = 31  # when nothing needs FX yet
PRICE_OVERLAP_DAYS = 5  # re-fetch a few recent days (late corrections, holidays)
BACKFILL_SLACK_DAYS = 7  # stored closes starting later than this after the first trade: backfill
RECENT_PRICE_DAYS = 14  # what `prime_prices` fetches for a new instrument
PRIME_CONCURRENCY = 6

# Currencies the ECB publishes reference rates for (current and historical).
# Requests to the ECB provider with any other code get a 422.
_ECB_CURRENCIES = frozenset(
    {
        "ARS",
        "AUD",
        "BGN",
        "BRL",
        "CAD",
        "CHF",
        "CNY",
        "CYP",
        "CZK",
        "DKK",
        "DZD",
        "EEK",
        "GBP",
        "GRD",
        "HKD",
        "HRK",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "ISK",
        "JPY",
        "KRW",
        "LTL",
        "LVL",
        "MAD",
        "MTL",
        "MXN",
        "MYR",
        "NOK",
        "NZD",
        "PHP",
        "PLN",
        "RON",
        "RUB",
        "SEK",
        "SGD",
        "SIT",
        "SKK",
        "THB",
        "TRY",
        "TWD",
        "USD",
        "ZAR",
    }
)

# Yahoo reports pence lines as "GBp" (and a few other minor units similarly).
_YAHOO_CURRENCIES = {"GBp": "GBX", "GBX": "GBX"}


class MarketDataError(Exception):
    """A provider failure with a message safe to show and store (no URLs or keys)."""


def describe(exc: BaseException) -> str:
    if isinstance(exc, MarketDataError):
        return str(exc)[:300]
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} from {exc.request.url.host}"
    if isinstance(exc, httpx.HTTPError) and _has_request(exc):
        return f"{type(exc).__name__} contacting {exc.request.url.host}"
    return type(exc).__name__


def _has_request(exc: httpx.HTTPError) -> bool:
    try:
        exc.request  # noqa: B018 - raises RuntimeError when unset
    except RuntimeError:
        return False
    return True


def _decimal(value: Any, places: int = 6) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    if not result.is_finite() or result <= 0:
        return None
    return result.quantize(Decimal(1).scaleb(-places))


# --- FX -----------------------------------------------------------------------------------


async def fetch_ecb_rates(
    http: httpx.AsyncClient, start: date, end: date, currencies: Sequence[str]
) -> list[tuple[date, str, Decimal]]:
    """ECB reference rates (EUR base) for `currencies` between `start` and `end`."""
    out: list[tuple[date, str, Decimal]] = []
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + timedelta(days=366))
        response = await http.get(
            FRANKFURTER_URL,
            params={
                "from": chunk_start.isoformat(),
                "to": chunk_end.isoformat(),
                "quotes": ",".join(sorted(currencies)),
            },
        )
        response.raise_for_status()
        for item in response.json():
            rate = _decimal(item.get("rate"), places=10)
            if item.get("base") == "EUR" and rate is not None:
                out.append((date.fromisoformat(item["date"]), item["quote"], rate))
        chunk_start = chunk_end + timedelta(days=1)
    return out


async def _currencies_in_use(db: AsyncSession) -> set[str]:
    currencies: set[str] = {"GBP", "USD"}
    for column in (
        Household.base_currency,
        Account.currency,
        Transaction.currency,
        Instrument.currency,
    ):
        currencies |= set(await db.scalars(select(column).distinct()))
    return needed_currencies(currencies)


async def update_fx(db: AsyncSession, http: httpx.AsyncClient, today: date) -> dict[str, int]:
    """Fetches missing ECB rates for every currency in use, back to the earliest transaction."""
    currencies = await _currencies_in_use(db) & _ECB_CURRENCIES
    earliest_needed = await db.scalar(select(func.min(Transaction.trade_date)))
    earliest_val = await db.scalar(select(func.min(AccountValuation.valuation_date)))
    candidates = [d for d in (earliest_needed, earliest_val) if d is not None]
    floor = min(candidates) if candidates else today - timedelta(days=FX_LOOKBACK_DAYS)

    stored = {
        c: (lo, hi)
        for c, lo, hi in (
            await db.execute(
                select(FxRate.currency, func.min(FxRate.rate_date), func.max(FxRate.rate_date))
                .where(FxRate.currency.in_(currencies))
                .group_by(FxRate.currency)
            )
        ).all()
    }
    start = today
    for currency in currencies:
        lo_hi = stored.get(currency)
        if lo_hi is None or lo_hi[0] > floor + timedelta(days=7):
            start = min(start, floor - timedelta(days=7))  # backfill (weekend/holiday margin)
        else:
            start = min(start, lo_hi[1] + timedelta(days=1))
    if start > today or not currencies:
        return {"currencies": len(currencies), "rates": 0}

    rows = await fetch_ecb_rates(http, start, today, sorted(currencies))
    if rows:
        stmt = insert(FxRate).values(
            [{"rate_date": d, "currency": c, "per_eur": r} for d, c, r in rows]
        )
        await db.execute(stmt.on_conflict_do_nothing())
    return {"currencies": len(currencies), "rates": len(rows)}


# --- prices -------------------------------------------------------------------------------


@dataclass
class PriceSeries:
    currency: str | None  # as reported by the provider, normalised (GBp -> GBX)
    closes: list[tuple[date, Decimal]] = field(default_factory=list)


async def fetch_yahoo(http: httpx.AsyncClient, symbol: str, start: date, end: date) -> PriceSeries:
    def epoch(d: date) -> int:
        return int(datetime.combine(d, time(), tzinfo=UTC).timestamp())

    response = await http.get(
        YAHOO_URL.format(symbol=symbol),
        params={
            "period1": epoch(start),
            "period2": epoch(end + timedelta(days=1)),
            "interval": "1d",
            "events": "split",
        },
        headers={"User-Agent": USER_AGENT},
    )
    if response.status_code == 404:
        raise MarketDataError(f"Yahoo doesn't know the symbol {symbol}")
    response.raise_for_status()
    results = (response.json().get("chart") or {}).get("result") or []
    if not results:
        raise MarketDataError(f"Yahoo returned no data for {symbol}")
    result = results[0]
    meta = result.get("meta") or {}
    raw_currency = meta.get("currency")
    currency = _YAHOO_CURRENCIES.get(raw_currency, raw_currency) if raw_currency else None
    tz_offset = int(meta.get("gmtoffset") or 0)
    timestamps = result.get("timestamp") or []
    quotes = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []

    # Yahoo's closes are split-adjusted; the ledger records splits as transactions, so undo
    # the adjustment: closes before a split are multiplied by its ratio.
    splits: list[tuple[date, Decimal]] = []
    for event in ((result.get("events") or {}).get("splits") or {}).values():
        num, den = _decimal(event.get("numerator")), _decimal(event.get("denominator"))
        if num and den and event.get("date"):
            day = datetime.fromtimestamp(int(event["date"]) + tz_offset, tz=UTC).date()
            splits.append((day, num / den))

    series = PriceSeries(currency)
    by_day: dict[date, Decimal] = {}
    for ts, close in zip(timestamps, closes, strict=False):
        price = _decimal(close)
        if price is None:
            continue
        day = datetime.fromtimestamp(ts + tz_offset, tz=UTC).date()
        if start <= day <= end:
            for split_day, ratio in splits:
                if day < split_day:
                    price *= ratio
            by_day[day] = price.quantize(Decimal("0.000001"))
    series.closes = sorted(by_day.items())
    return series


async def fetch_eodhd(
    http: httpx.AsyncClient, symbol: str, start: date, end: date, api_key: str
) -> PriceSeries:
    response = await http.get(
        EODHD_URL.format(symbol=symbol),
        params={
            "from": start.isoformat(),
            "to": end.isoformat(),
            "fmt": "json",
            "api_token": api_key,
        },
    )
    if response.status_code == 404:
        raise MarketDataError(f"EODHD doesn't know the symbol {symbol}")
    response.raise_for_status()
    series = PriceSeries(currency=None)
    for item in response.json():
        price = _decimal(item.get("close"))
        if price is not None:
            series.closes.append((date.fromisoformat(item["date"]), price))
    series.closes.sort()
    return series


def _to_instrument_currency(
    series: PriceSeries, instrument_currency: str, symbol: str
) -> list[tuple[date, Decimal]]:
    reported = series.currency
    if reported is None or reported == instrument_currency:
        return series.closes
    factor = {("GBP", "GBX"): Decimal(100), ("GBX", "GBP"): Decimal("0.01")}.get(
        (reported, instrument_currency)
    )
    if factor is None:
        raise MarketDataError(
            f"{symbol} is quoted in {reported}, but the instrument's currency is "
            f"{instrument_currency}"
        )
    return [(d, (p * factor).quantize(Decimal("0.000001"))) for d, p in series.closes]


@dataclass
class PriceUpdateResult:
    instruments: int = 0
    prices: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def stats(self) -> dict[str, int]:
        return {"instruments": self.instruments, "prices": self.prices, "failed": self.failed}


async def update_prices(
    db: AsyncSession,
    http: httpx.AsyncClient,
    household_id: uuid.UUID,
    today: date,
    *,
    eodhd_api_key: str | None = None,
) -> PriceUpdateResult:
    """Fetches closes for every instrument the household has transacted in, from its first
    transaction (or the last stored price) to today. Manual prices are never overwritten."""
    result = PriceUpdateResult()
    first_trade = dict(
        (
            await db.execute(
                select(Transaction.instrument_id, func.min(Transaction.trade_date))
                .where(
                    Transaction.household_id == household_id,
                    Transaction.instrument_id.is_not(None),
                )
                .group_by(Transaction.instrument_id)
            )
        ).all()
    )
    if not first_trade:
        return result
    stored = {
        iid: (lo, hi)
        for iid, lo, hi in (
            await db.execute(
                select(Price.instrument_id, func.min(Price.price_date), func.max(Price.price_date))
                .where(Price.household_id == household_id, Price.source != PriceSource.MANUAL)
                .group_by(Price.instrument_id)
            )
        ).all()
    }
    instruments = (
        await db.scalars(
            select(Instrument).where(
                Instrument.household_id == household_id,
                Instrument.id.in_(list(first_trade)),
                Instrument.price_source.in_([PriceSource.YAHOO, PriceSource.EODHD]),
            )
        )
    ).all()

    for instrument in instruments:
        source = instrument.price_source
        symbol = instrument.symbol_for(SymbolSource(source.value))
        if not symbol:
            result.failed += 1
            result.errors.append(f"{instrument.name} has no {source.value} symbol")
            continue
        if source is PriceSource.EODHD and not eodhd_api_key:
            result.failed += 1
            result.errors.append("EODHD prices need FIREPLAN_EODHD_API_KEY")
            continue
        first = first_trade[instrument.id]
        start = first - timedelta(days=7)
        lo_hi = stored.get(instrument.id)
        # Continue from the last stored close, unless the stored closes start well after the
        # first trade (e.g. only the recent ones `prime_prices` fetched): then backfill.
        if lo_hi is not None and lo_hi[0] <= first + timedelta(days=BACKFILL_SLACK_DAYS):
            start = max(start, lo_hi[1] - timedelta(days=PRICE_OVERLAP_DAYS))
        if start > today:
            continue
        result.instruments += 1
        try:
            if source is PriceSource.YAHOO:
                series = await fetch_yahoo(http, symbol, start, today)
            else:
                assert eodhd_api_key is not None
                series = await fetch_eodhd(http, symbol, start, today, eodhd_api_key)
            closes = _to_instrument_currency(series, instrument.currency, symbol)
        except (httpx.HTTPError, MarketDataError, ValueError, KeyError) as exc:
            result.failed += 1
            result.errors.append(describe(exc))
            continue
        result.prices += await _store_closes(db, household_id, instrument.id, source, closes)
    return result


async def _store_closes(
    db: AsyncSession,
    household_id: uuid.UUID,
    instrument_id: uuid.UUID,
    source: PriceSource,
    closes: Sequence[tuple[date, Decimal]],
) -> int:
    """Upserts closes; manual prices are never overwritten."""
    if not closes:
        return 0
    stmt = insert(Price).values(
        [
            {
                "instrument_id": instrument_id,
                "price_date": d,
                "household_id": household_id,
                "close": p,
                "source": source,
            }
            for d, p in closes
        ]
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[Price.instrument_id, Price.price_date],
        set_={"close": stmt.excluded.close, "source": stmt.excluded.source},
        where=Price.source != PriceSource.MANUAL,
    )
    await db.execute(stmt)
    return len(closes)


async def prime_prices(
    db: AsyncSession,
    http: httpx.AsyncClient,
    household_id: uuid.UUID,
    instruments: Sequence[Instrument],
    today: date,
) -> int:
    """Recent Yahoo closes for instruments that have no prices yet, so a just-created
    instrument is valued at a market price straight away rather than at its last trade price.
    The full history follows with the next refresh (`update_prices` backfills it).

    Best effort, while serving a request: the fetches run concurrently on the request's HTTP
    client (5 s timeout); failures are skipped and the next refresh retries. EODHD-priced
    instruments wait for the refresh (its free plan allows few calls a day). Returns the
    number of closes stored."""
    targets = {
        i.id: (i, symbol)
        for i in instruments
        if i.price_source is PriceSource.YAHOO and (symbol := i.symbol_for(SymbolSource.YAHOO))
    }
    if not targets:
        return 0
    priced = set(
        await db.scalars(
            select(Price.instrument_id)
            .where(Price.household_id == household_id, Price.instrument_id.in_(list(targets)))
            .distinct()
        )
    )
    todo = [(i, symbol) for iid, (i, symbol) in targets.items() if iid not in priced]
    if not todo:
        return 0
    start = today - timedelta(days=RECENT_PRICE_DAYS)
    semaphore = asyncio.Semaphore(PRIME_CONCURRENCY)

    async def fetch(symbol: str) -> PriceSeries:
        async with semaphore:
            return await fetch_yahoo(http, symbol, start, today)

    # No DB use while the requests run (the session isn't safe for concurrent use).
    results = await asyncio.gather(*(fetch(s) for _, s in todo), return_exceptions=True)
    stored = 0
    for (instrument, symbol), series in zip(todo, results, strict=True):
        if isinstance(series, BaseException):
            if not isinstance(series, (httpx.HTTPError, MarketDataError, ValueError, KeyError)):
                raise series
            continue
        try:
            closes = _to_instrument_currency(series, instrument.currency, symbol)
        except MarketDataError:
            continue
        stored += await _store_closes(db, household_id, instrument.id, PriceSource.YAHOO, closes)
    return stored
