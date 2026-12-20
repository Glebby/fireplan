"""Built-in catalogue of common UK-investor instruments: default name, asset-class split and price
symbol when an instrument is created from a known ISIN or ticker. Users can override everything.

ISINs, LSE tickers, quote currencies and Yahoo symbols were checked against justETF, issuer sites
and Yahoo's chart API in December 2026. One ISIN can trade on several lines in different
currencies (e.g. CSP1 in GBX, CSPX in USD), so entries are keyed by ticker. Splits are
approximate: all-world funds ~90% developed / ~10% emerging; LifeStrategy funds use their headline
equity/bond split.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from fireplan.models import AssetClass, InstrumentKind

D = Decimal
_EQ = AssetClass.GLOBAL_EQUITY
_EM = AssetClass.EM_EQUITY


@dataclass(frozen=True)
class CatalogueEntry:
    ticker: str
    name: str
    isin: str
    currency: str  # quote currency of the line (GBX = pence)
    kind: InstrumentKind
    allocation: dict[AssetClass, Decimal]
    yahoo_symbol: str | None = field(default=None)


def _etf(
    ticker: str, name: str, isin: str, currency: str, allocation: dict[AssetClass, Decimal]
) -> CatalogueEntry:
    return CatalogueEntry(
        ticker, name, isin, currency, InstrumentKind.ETF, allocation, f"{ticker}.L"
    )


def _lifestrategy(equity: int, isin: str, yahoo: str) -> CatalogueEntry:
    eq = D(equity) / 100
    allocation = {_EQ: eq, AssetClass.GLOBAL_BONDS: 1 - eq} if equity < 100 else {_EQ: D(1)}
    return CatalogueEntry(
        f"LS{equity}",
        f"Vanguard LifeStrategy {equity}% Equity Fund A Acc",
        isin,
        "GBP",
        InstrumentKind.FUND,
        allocation,
        yahoo,
    )


ALL_WORLD = {_EQ: D("0.9"), _EM: D("0.1")}

CATALOGUE: tuple[CatalogueEntry, ...] = (
    _etf("VWRL", "Vanguard FTSE All-World UCITS ETF (USD) Dist", "IE00B3RBWM25", "GBP", ALL_WORLD),
    _etf("VWRP", "Vanguard FTSE All-World UCITS ETF (USD) Acc", "IE00BK5BQT80", "GBP", ALL_WORLD),
    _etf(
        "VUKE",
        "Vanguard FTSE 100 UCITS ETF (GBP) Dist",
        "IE00B810Q511",
        "GBP",
        {AssetClass.UK_EQUITY: D(1)},
    ),
    _etf("VUSA", "Vanguard S&P 500 UCITS ETF (USD) Dist", "IE00B3XXRP09", "GBP", {_EQ: D(1)}),
    _etf(
        "VEVE",
        "Vanguard FTSE Developed World UCITS ETF (USD) Dist",
        "IE00BKX55T58",
        "GBP",
        {_EQ: D(1)},
    ),
    _etf(
        "VFEM",
        "Vanguard FTSE Emerging Markets UCITS ETF (USD) Dist",
        "IE00B3VVMM84",
        "GBP",
        {_EM: D(1)},
    ),
    _etf(
        "VGOV",
        "Vanguard U.K. Gilt UCITS ETF (GBP) Dist",
        "IE00B42WWV65",
        "GBP",
        {AssetClass.UK_GILTS: D(1)},
    ),
    _etf(
        "VAGS",
        "Vanguard Global Aggregate Bond UCITS ETF GBP Hedged Acc",
        "IE00BG47K971",
        "GBP",
        {AssetClass.GLOBAL_BONDS: D(1)},
    ),
    _etf("SWDA", "iShares Core MSCI World UCITS ETF USD (Acc)", "IE00B4L5Y983", "GBX", {_EQ: D(1)}),
    _etf(
        "ISF",
        "iShares Core FTSE 100 UCITS ETF GBP (Dist)",
        "IE0005042456",
        "GBX",
        {AssetClass.UK_EQUITY: D(1)},
    ),
    _etf("CSP1", "iShares Core S&P 500 UCITS ETF USD (Acc)", "IE00B5BMR087", "GBX", {_EQ: D(1)}),
    _etf("CSPX", "iShares Core S&P 500 UCITS ETF USD (Acc)", "IE00B5BMR087", "USD", {_EQ: D(1)}),
    _etf("EMIM", "iShares Core MSCI EM IMI UCITS ETF (Acc)", "IE00BKM4GZ66", "GBX", {_EM: D(1)}),
    _etf("EIMI", "iShares Core MSCI EM IMI UCITS ETF (Acc)", "IE00BKM4GZ66", "USD", {_EM: D(1)}),
    _etf(
        "IGLT",
        "iShares Core UK Gilts UCITS ETF GBP (Dist)",
        "IE00B1FZSB30",
        "GBP",
        {AssetClass.UK_GILTS: D(1)},
    ),
    _etf(
        "INXG",
        "iShares £ Index-Linked Gilts UCITS ETF GBP (Dist)",
        "IE00B1FZSD53",
        "GBP",
        {AssetClass.UK_INDEX_LINKED_GILTS: D(1)},
    ),
    _etf(
        "AGBP",
        "iShares Core Global Aggregate Bond UCITS ETF GBP Hedged (Dist)",
        "IE00BF540Y54",
        "GBP",
        {AssetClass.GLOBAL_BONDS: D(1)},
    ),
    _etf(
        "SLXX",
        "iShares Core £ Corp Bond UCITS ETF GBP (Dist)",
        "IE00B00FV011",
        "GBP",
        {AssetClass.CORPORATE_BONDS: D(1)},
    ),
    _etf(
        "SGLN", "iShares Physical Gold ETC", "IE00B4ND3602", "GBX", {AssetClass.COMMODITIES: D(1)}
    ),
    _etf(
        "IUKP",
        "iShares UK Property UCITS ETF GBP (Dist)",
        "IE00B1TXLS18",
        "GBX",
        {AssetClass.PROPERTY: D(1)},
    ),
    _etf(
        "CSH2",
        "Amundi Smart Overnight Return UCITS ETF GBP Hedged Acc",
        "LU1230136894",
        "GBX",
        {AssetClass.CASH: D(1)},
    ),
    _etf(
        "XSTR",
        "Xtrackers II GBP Overnight Rate Swap UCITS ETF 1D",
        "LU0321464652",
        "GBX",
        {AssetClass.CASH: D(1)},
    ),
    _lifestrategy(20, "GB00B4NXY349", "0P0000TKZG.L"),
    _lifestrategy(40, "GB00B3ZHN960", "0P0000TKZI.L"),
    _lifestrategy(60, "GB00B3TYHH97", "0P0000TKZK.L"),
    _lifestrategy(80, "GB00B4PQW151", "0P0000TKZM.L"),
    _lifestrategy(100, "GB00B41XG308", "0P0000TKZO.L"),
)

_BY_TICKER = {e.ticker: e for e in CATALOGUE}


def find(*, ticker: str | None = None, isin: str | None = None) -> CatalogueEntry | None:
    """Look up by ticker, else by ISIN (preferring the sterling line when several exist)."""
    if ticker:
        entry = _BY_TICKER.get(ticker.upper().removesuffix(".L"))
        if entry:
            return entry
    if isin:
        matches = [e for e in CATALOGUE if e.isin == isin.upper()]
        matches.sort(key=lambda e: e.currency not in ("GBP", "GBX"))
        return matches[0] if matches else None
    return None


def search(query: str | None, limit: int = 50) -> list[CatalogueEntry]:
    if not query:
        return list(CATALOGUE[:limit])
    q = query.strip().lower()
    return [
        e for e in CATALOGUE if q in e.ticker.lower() or q in e.name.lower() or q in e.isin.lower()
    ][:limit]
