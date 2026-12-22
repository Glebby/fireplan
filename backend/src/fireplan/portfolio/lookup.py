"""Online instrument lookup (ADR 0009): Yahoo search (free, no key) and, when
`FIREPLAN_EODHD_API_KEY` is set, EODHD search first (it returns ISINs).

Pure parsing and line-picking functions, plus a best-effort fetch layer with a per-household
cache (`instrument_lookups`, 30 days). Only fund names, tickers and ISINs are sent; never amounts
or holdings. Never log queries or URLs (EODHD keys travel in the query string): a provider error
is logged as its host and status only, and counts as "no result".
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from typing import Any, Literal
from urllib.parse import quote

import httpx
import structlog
from fireplan.models import InstrumentKind
from fireplan.portfolio.market_data import USER_AGENT, YAHOO_URL, describe
from fireplan.repositories.portfolio import InstrumentLookupsRepository

log = structlog.get_logger("fireplan.lookup")

Provider = Literal["yahoo", "eodhd"]
YAHOO: Provider = "yahoo"
EODHD: Provider = "eodhd"
# Cache entries for a Yahoo symbol's quote currency (from the chart endpoint).
YAHOO_CURRENCY = "yahoo-currency"

YAHOO_SEARCH_URL = "https://query2.finance.yahoo.com/v1/finance/search"
EODHD_SEARCH_URL = "https://eodhd.com/api/search/{query}"
TIMEOUT = httpx.Timeout(5.0)
TTL = timedelta(days=30)
MAX_QUERY = 200

STERLING = frozenset({"GBP", "GBX"})
_CURRENCIES = {"GBp": "GBX", "GBX": "GBX", "GBP": "GBP"}
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")

_YAHOO_KINDS = {
    "ETF": InstrumentKind.ETF,
    "MUTUALFUND": InstrumentKind.FUND,
    "EQUITY": InstrumentKind.STOCK,
}
_EODHD_KINDS = {
    "etf": InstrumentKind.ETF,
    "fund": InstrumentKind.FUND,
    "mutual fund": InstrumentKind.FUND,
    "common stock": InstrumentKind.STOCK,
    "preferred stock": InstrumentKind.STOCK,
    "bond": InstrumentKind.BOND,
}
# Words dropped from a name before searching: Yahoo's search finds nothing for full broker
# descriptions ("... UCITS ETF USD Acc GBP"), but does for the distinctive part.
_NAME_NOISE = frozenset(
    {
        "acc",
        "accumulating",
        "accumulation",
        "dist",
        "distributing",
        "distribution",
        "inc",
        "income",
        "ucits",
        "etf",
        "etc",
        "fund",
        "class",
        "shares",
        "units",
        "gbp",
        "gbx",
        "usd",
        "eur",
        "chf",
        "jpy",
        "hedged",
    }
)


@dataclass(frozen=True)
class Hit:
    """One listing from a provider's search, normalised."""

    provider: Provider
    symbol: str  # provider-native: "BTEK.L" (Yahoo), "BTEK.LSE" (EODHD)
    ticker: str
    exchange: str | None  # "LSE" for London on both providers
    name: str
    kind: InstrumentKind
    currency: str | None = None  # GBP/GBX/USD...; None until resolved (Yahoo search)
    isin: str | None = None

    @property
    def is_lse(self) -> bool:
        return self.exchange == "LSE"

    @property
    def yahoo_symbol(self) -> str | None:
        """Yahoo's symbol for this listing (Yahoo hits, and EODHD hits on the LSE)."""
        if self.provider == YAHOO:
            return self.symbol
        return f"{self.ticker}.L" if self.is_lse else None

    @property
    def eodhd_symbol(self) -> str | None:
        return self.symbol if self.provider == EODHD else None

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "kind": self.kind.value}

    @classmethod
    def from_json(cls, data: Any) -> Hit | None:
        try:
            return cls(
                provider=data["provider"],
                symbol=data["symbol"],
                ticker=data["ticker"],
                exchange=data.get("exchange"),
                name=data["name"],
                kind=InstrumentKind(data["kind"]),
                currency=data.get("currency"),
                isin=data.get("isin"),
            )
        except (KeyError, TypeError, ValueError):
            return None


# --- queries ------------------------------------------------------------------------------


def is_isin(text: str | None) -> bool:
    return bool(text) and bool(ISIN_RE.match((text or "").strip().upper()))


def clean_name(name: str) -> str:
    """The searchable part of a broker's description: share class, currencies and generic words
    removed ("iShares Core FTSE 100 UCITS ETF GBP (Dist)" -> "ishares core ftse 100")."""
    words = re.findall(r"[a-z0-9&%.'-]+", name.lower())
    kept = [w for w in words if w.strip(".-'") and w.strip(".-'") not in _NAME_NOISE]
    return " ".join(kept)[:MAX_QUERY].strip()


def isin_query(isin: str) -> str:
    return isin.strip().upper()


def ticker_query(ticker: str) -> str:
    return ticker.strip().upper()[:MAX_QUERY]


def text_query(text: str) -> str:
    """A free-text search from the app: an ISIN or ticker as typed, else a cleaned name."""
    stripped = " ".join(text.split())
    if is_isin(stripped):
        return isin_query(stripped)
    if re.fullmatch(r"[A-Za-z0-9.]{1,12}", stripped):
        return ticker_query(stripped)
    return clean_name(stripped) or stripped.lower()[:MAX_QUERY]


# --- parsing ------------------------------------------------------------------------------


def normalise_currency(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    return _CURRENCIES.get(value, value.upper())


def parse_yahoo_search(payload: Any, query: str) -> list[Hit]:
    """Yahoo search results. They carry no currency or ISIN; when the query was an ISIN, the
    hits are Yahoo's listings for it, so they're tagged with it."""
    isin = isin_query(query) if is_isin(query) else None
    out: list[Hit] = []
    for item in (payload or {}).get("quotes") or []:
        if not isinstance(item, dict):
            continue
        symbol, kind = item.get("symbol"), _YAHOO_KINDS.get(str(item.get("quoteType")))
        if not isinstance(symbol, str) or not symbol or kind is None:
            continue
        ticker, _, suffix = symbol.partition(".")
        exchange = item.get("exchange")
        if suffix == "L":
            exchange = "LSE"
        name = item.get("longname") or item.get("shortname") or symbol
        out.append(
            Hit(
                provider=YAHOO,
                symbol=symbol,
                ticker=ticker,
                exchange=exchange if isinstance(exchange, str) else None,
                name=str(name).strip()[:200],
                kind=kind,
                isin=isin,
            )
        )
    return out


def parse_yahoo_currency(payload: Any) -> str | None:
    """The quote currency in a Yahoo chart response (`meta.currency`, GBp -> GBX)."""
    results = ((payload or {}).get("chart") or {}).get("result") or []
    if not results or not isinstance(results[0], dict):
        return None
    return normalise_currency((results[0].get("meta") or {}).get("currency"))


def parse_eodhd_search(payload: Any) -> list[Hit]:
    out: list[Hit] = []
    for item in payload if isinstance(payload, list) else []:
        if not isinstance(item, dict):
            continue
        code, exchange = item.get("Code"), item.get("Exchange")
        if not isinstance(code, str) or not code or not isinstance(exchange, str) or not exchange:
            continue
        kind = _EODHD_KINDS.get(str(item.get("Type") or "").strip().lower(), InstrumentKind.OTHER)
        isin = item.get("ISIN")
        out.append(
            Hit(
                provider=EODHD,
                symbol=f"{code}.{exchange}",
                ticker=code,
                exchange=exchange,
                name=str(item.get("Name") or code).strip()[:200],
                kind=kind,
                currency=normalise_currency(item.get("Currency")),
                isin=isin.strip().upper() if isinstance(isin, str) and is_isin(isin) else None,
            )
        )
    return out


# --- picking the line ---------------------------------------------------------------------


def rank(hits: Iterable[Hit]) -> list[Hit]:
    """LSE listings first, then sterling, then the provider's order. Unknown currencies sit
    between sterling and others."""

    def key(h: Hit) -> tuple[bool, int]:
        currency = 1 if h.currency is None else (0 if h.currency in STERLING else 2)
        return (not h.is_lse, currency)

    return sorted(hits, key=key)


def exact(hits: Iterable[Hit], *, isin: str | None = None, ticker: str | None = None) -> list[Hit]:
    """Hits with the same identifier: the ISIN, else the exchange ticker on the LSE."""
    if isin:
        return [h for h in hits if h.isin == isin.upper()]
    if ticker:
        return [h for h in hits if h.is_lse and h.ticker.upper() == ticker.upper()]
    return []


def single_lse_sterling(hits: Sequence[Hit]) -> Hit | None:
    """The only LSE listing in GBP/GBX among `hits` (all with the row's identifier), if exactly
    one. Listings whose currency isn't known yet count as candidates; the caller must resolve
    the currency and check it's sterling before relying on the result (ADR 0009, auto-map)."""
    lse = [h for h in hits if h.is_lse and (h.currency is None or h.currency in STERLING)]
    return lse[0] if len(lse) == 1 else None


# --- fetching -----------------------------------------------------------------------------


async def fetch_yahoo_search(http: httpx.AsyncClient, query: str) -> list[Hit]:
    response = await http.get(
        YAHOO_SEARCH_URL,
        params={"q": query, "quotesCount": 10, "newsCount": 0},
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return parse_yahoo_search(response.json(), query)


async def fetch_yahoo_currency(http: httpx.AsyncClient, symbol: str) -> str | None:
    response = await http.get(
        YAHOO_URL.format(symbol=quote(symbol, safe=".^=-")),
        params={"range": "5d", "interval": "1d"},
        headers={"User-Agent": USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return parse_yahoo_currency(response.json())


async def fetch_eodhd_search(http: httpx.AsyncClient, query: str, api_key: str) -> list[Hit]:
    response = await http.get(
        EODHD_SEARCH_URL.format(query=quote(query, safe="")),
        params={"api_token": api_key, "fmt": "json", "limit": 15},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return parse_eodhd_search(response.json())


_FAILURES = (httpx.HTTPError, ValueError, KeyError, TypeError)


class Lookup:
    """Best-effort online search for one household. Disabled: no HTTP and no cache reads.
    `cache_only`: reads the cache, never calls a provider (the import preview GET)."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        cache: InstrumentLookupsRepository,
        *,
        enabled: bool,
        eodhd_api_key: str | None = None,
        cache_only: bool = False,
    ) -> None:
        self.http = http
        self.cache = cache
        self.enabled = enabled
        self.eodhd_api_key = eodhd_api_key or None
        self.cache_only = cache_only

    def offline(self) -> Lookup:
        """The same lookup, reading the cache only."""
        return Lookup(
            self.http,
            self.cache,
            enabled=self.enabled,
            eodhd_api_key=self.eodhd_api_key,
            cache_only=True,
        )

    @property
    def providers(self) -> list[Provider]:
        return [EODHD, YAHOO] if self.eodhd_api_key else [YAHOO]

    async def search(self, query: str) -> list[Hit]:
        return (await self.search_many([query]))[query]

    async def search_many(self, queries: Iterable[str]) -> dict[str, list[Hit]]:
        """Hits for each normalised query: EODHD first when configured, then Yahoo for the
        queries EODHD found nothing for. Provider calls run concurrently."""
        wanted = [q for q in dict.fromkeys(queries) if q]
        out: dict[str, list[Hit]] = {q: [] for q in wanted}
        if not self.enabled:
            return out
        pending = wanted
        for provider in self.providers:
            if not pending:
                break
            found = await self._search_provider(provider, pending)
            for q, hits in found.items():
                out[q] = hits
            pending = [q for q in pending if not out[q]]
        return out

    async def _search_provider(
        self, provider: Provider, queries: list[str]
    ) -> dict[str, list[Hit]]:
        found: dict[str, list[Hit]] = {}
        misses: list[str] = []
        for q in queries:
            row = await self.cache.fresh(provider, q, TTL)
            if row is not None:
                found[q] = [h for h in map(Hit.from_json, row.results or []) if h is not None]
            elif not self.cache_only:
                misses.append(q)
        if misses:
            fetched = await asyncio.gather(*(self._fetch(provider, q) for q in misses))
            for q, hits in zip(misses, fetched, strict=True):
                if hits is None:
                    continue  # a provider error isn't cached: try again next time
                await self.cache.save(provider, q, [h.to_json() for h in hits])
                found[q] = hits
        return found

    async def _fetch(self, provider: Provider, query: str) -> list[Hit] | None:
        try:
            if provider == EODHD:
                assert self.eodhd_api_key is not None
                return await fetch_eodhd_search(self.http, query, self.eodhd_api_key)
            return await fetch_yahoo_search(self.http, query)
        except _FAILURES as exc:
            log.info("lookup_failed", provider=provider, error=describe(exc))
            return None

    async def with_currency(self, hit: Hit) -> Hit:
        """`hit` with its quote currency, from Yahoo's chart endpoint when the search didn't
        give one (cached like searches). Unchanged when it can't be found."""
        if hit.currency is not None or not self.enabled:
            return hit
        symbol = hit.yahoo_symbol
        if symbol is None:
            return hit
        row = await self.cache.fresh(YAHOO_CURRENCY, symbol, TTL)
        if row is not None:
            cached = row.results.get("currency") if isinstance(row.results, dict) else None
            return replace(hit, currency=normalise_currency(cached))
        if self.cache_only:
            return hit
        try:
            currency = await fetch_yahoo_currency(self.http, symbol)
        except _FAILURES as exc:
            log.info("lookup_failed", provider=YAHOO_CURRENCY, error=describe(exc))
            return hit
        await self.cache.save(YAHOO_CURRENCY, symbol, {"currency": currency})
        return replace(hit, currency=currency)

    async def find(self, provider: str, symbol: str) -> Hit | None:
        """A hit from an earlier search (the cache), by provider and symbol."""
        if not self.enabled:
            return None
        for results in await self.cache.containing(provider, symbol, TTL):
            for item in results if isinstance(results, list) else []:
                hit = Hit.from_json(item)
                if hit is not None and hit.provider == provider and hit.symbol == symbol:
                    return hit
        return None
