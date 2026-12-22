"""Online instrument lookup: provider parsing, line picking and the asset-class guesser (pure).
Response shapes recorded from the real APIs (Dec 2026); names and identifiers are fictional."""

from __future__ import annotations

from decimal import Decimal

import pytest
from fireplan.models import AssetClass, InstrumentKind
from fireplan.portfolio import asset_guess
from fireplan.portfolio import lookup as lk

# GET query2.finance.yahoo.com/v1/finance/search?q=EXRB (trimmed: Yahoo also sends news etc.)
YAHOO_SEARCH = {
    "explains": [],
    "count": 4,
    "quotes": [
        {
            "exchange": "GER",
            "shortname": "Example Robotics UCITS ETF R",
            "quoteType": "ETF",
            "symbol": "EXRB.DE",
            "index": "quotes",
            "score": 20001.0,
            "typeDisp": "ETF",
            "longname": "Example Robotics UCITS ETF USD (Acc)",
            "exchDisp": "XETRA",
            "isYahooFinance": True,
        },
        {
            "exchange": "LSE",
            "shortname": "EXAMPLE FUNDS PLC EXAMPLE ROBOT",
            "quoteType": "ETF",
            "symbol": "EXRB.L",
            "index": "quotes",
            "score": 20000.0,
            "typeDisp": "ETF",
            "longname": "Example Robotics UCITS ETF USD (Acc)",
            "exchDisp": "London",
            "isYahooFinance": True,
        },
        {
            "exchange": "PNK",
            "shortname": None,
            "quoteType": "MUTUALFUND",
            "symbol": "EXRBF",
            "longname": "Example Funds plc - Example Robotics UCITS ETF",
            "exchDisp": "OTC Markets",
        },
        {"exchange": "CCY", "quoteType": "CURRENCY", "symbol": "EXRBUSD=X", "shortname": "x"},
    ],
    "news": [],
}

# GET query1.finance.yahoo.com/v8/finance/chart/EXRB.L?range=5d (meta trimmed)
YAHOO_CHART = {
    "chart": {
        "result": [
            {
                "meta": {
                    "currency": "GBp",
                    "symbol": "EXRB.L",
                    "exchangeName": "LSE",
                    "instrumentType": "ETF",
                    "longName": "Example Robotics UCITS ETF USD (Acc)",
                },
                "timestamp": [1766390400],
                "indicators": {"quote": [{"close": [512.5]}]},
            }
        ],
        "error": None,
    }
}

# GET eodhd.com/api/search/XS0000000001?api_token=...&fmt=json
EODHD_SEARCH = [
    {
        "Code": "EXRB",
        "Exchange": "LSE",
        "Name": "Example Robotics UCITS ETF USD (Acc)",
        "Type": "ETF",
        "Country": "UK",
        "Currency": "GBX",
        "ISIN": "XS0000000001",
        "isPrimary": True,
        "previousClose": 512.5,
        "previousCloseDate": "2026-12-21",
    },
    {
        "Code": "EXRD",
        "Exchange": "LSE",
        "Name": "Example Robotics UCITS ETF USD (Acc)",
        "Type": "ETF",
        "Country": "UK",
        "Currency": "USD",
        "ISIN": "XS0000000001",
        "isPrimary": False,
    },
    {
        "Code": "EXRB",
        "Exchange": "XETRA",
        "Name": "Example Robotics UCITS ETF USD (Acc)",
        "Type": "ETF",
        "Country": "Germany",
        "Currency": "EUR",
        "ISIN": None,
    },
]


def test_parses_yahoo_search_results() -> None:
    hits = lk.parse_yahoo_search(YAHOO_SEARCH, "EXRB")
    assert [h.symbol for h in hits] == ["EXRB.DE", "EXRB.L", "EXRBF"]  # currency pairs dropped
    lse = hits[1]
    assert (lse.ticker, lse.exchange, lse.kind, lse.currency, lse.isin) == (
        "EXRB",
        "LSE",
        InstrumentKind.ETF,
        None,
        None,
    )
    assert lse.name == "Example Robotics UCITS ETF USD (Acc)"
    assert lse.yahoo_symbol == "EXRB.L" and lse.eodhd_symbol is None
    assert hits[2].kind is InstrumentKind.FUND and hits[2].exchange == "PNK"
    # Searched by ISIN: Yahoo's listings for it carry the ISIN.
    assert {h.isin for h in lk.parse_yahoo_search(YAHOO_SEARCH, "xs0000000001")} == {"XS0000000001"}
    assert lk.parse_yahoo_search({}, "x") == [] and lk.parse_yahoo_search(None, "x") == []


def test_parses_yahoo_chart_currency() -> None:
    assert lk.parse_yahoo_currency(YAHOO_CHART) == "GBX"
    assert lk.parse_yahoo_currency({"chart": {"result": [{"meta": {"currency": "USD"}}]}}) == "USD"
    assert lk.parse_yahoo_currency({"chart": {"result": None}}) is None


def test_parses_eodhd_search_results() -> None:
    hits = lk.parse_eodhd_search(EODHD_SEARCH)
    assert [h.symbol for h in hits] == ["EXRB.LSE", "EXRD.LSE", "EXRB.XETRA"]
    gbx = hits[0]
    assert (gbx.provider, gbx.ticker, gbx.exchange, gbx.currency, gbx.isin) == (
        "eodhd",
        "EXRB",
        "LSE",
        "GBX",
        "XS0000000001",
    )
    # LSE listings also get a Yahoo symbol (prices come from Yahoo; ADR 0009).
    assert (gbx.yahoo_symbol, gbx.eodhd_symbol) == ("EXRB.L", "EXRB.LSE")
    assert hits[2].yahoo_symbol is None and hits[2].isin is None
    assert lk.parse_eodhd_search({"error": "x"}) == []


def test_hits_round_trip_through_the_cache_format() -> None:
    hit = lk.parse_eodhd_search(EODHD_SEARCH)[0]
    assert lk.Hit.from_json(hit.to_json()) == hit
    assert lk.Hit.from_json({"provider": "yahoo"}) is None


def test_queries() -> None:
    assert lk.clean_name("Example Robotics ETF USD Acc GBP") == "example robotics"
    assert lk.clean_name("Example S&P 500 UCITS ETF (USD) Dist") == "example s&p 500"
    assert lk.clean_name("Example Fallen Angels High Yield Corp Bond ETF USD Dist GBP") == (
        "example fallen angels high yield corp bond"
    )
    assert lk.text_query(" xs0000000001 ") == "XS0000000001"
    assert lk.text_query("exrb") == "EXRB"
    assert lk.text_query("Example  Robotics UCITS ETF") == "example robotics"


def _hit(
    symbol: str, exchange: str | None, currency: str | None, isin: str | None = None
) -> lk.Hit:
    return lk.Hit(
        "eodhd", symbol, symbol.split(".")[0], exchange, symbol, InstrumentKind.ETF, currency, isin
    )


def test_line_picking_prefers_lse_sterling() -> None:
    usd_lse = _hit("EXRD.LSE", "LSE", "USD", "XS0000000001")
    gbx_lse = _hit("EXRB.LSE", "LSE", "GBX", "XS0000000001")
    eur = _hit("EXRB.XETRA", "XETRA", "EUR", "XS0000000001")
    unknown_lse = _hit("EXRC.LSE", "LSE", None)
    assert lk.rank([eur, usd_lse, unknown_lse, gbx_lse]) == [gbx_lse, unknown_lse, usd_lse, eur]

    same_isin = lk.exact([eur, usd_lse, gbx_lse, unknown_lse], isin="xs0000000001")
    assert same_isin == [eur, usd_lse, gbx_lse]
    assert lk.exact([eur, usd_lse, gbx_lse], ticker="exrb") == [gbx_lse]  # LSE only
    assert lk.exact([eur], ticker="EXRB") == [] and lk.exact([eur]) == []


def test_auto_map_needs_exactly_one_lse_sterling_listing() -> None:
    usd_lse = _hit("EXRD.LSE", "LSE", "USD", "XS0000000001")
    gbx_lse = _hit("EXRB.LSE", "LSE", "GBX", "XS0000000001")
    gbp_lse = _hit("EXRP.LSE", "LSE", "GBP", "XS0000000001")
    eur = _hit("EXRB.XETRA", "XETRA", "EUR", "XS0000000001")
    assert lk.single_lse_sterling([eur, usd_lse, gbx_lse]) == gbx_lse
    assert lk.single_lse_sterling([gbx_lse, gbp_lse]) is None  # two sterling lines: ask
    assert lk.single_lse_sterling([usd_lse, eur]) is None
    assert lk.single_lse_sterling([]) is None
    # A Yahoo listing's currency isn't known yet: it's a candidate, to be checked after.
    yahoo = lk.parse_yahoo_search(YAHOO_SEARCH, "EXRB")
    assert lk.single_lse_sterling(lk.exact(yahoo, ticker="EXRB")) == yahoo[1]


@pytest.mark.parametrize(
    ("name", "kind", "expected"),
    [
        ("Example Physical Gold ETC", InstrumentKind.STOCK, {AssetClass.COMMODITIES: 1}),
        ("Example Broad Commodities Swap", InstrumentKind.ETF, {AssetClass.COMMODITIES: 1}),
        (
            "Example £ Index-Linked Gilts ETF",
            InstrumentKind.ETF,
            {AssetClass.UK_INDEX_LINKED_GILTS: 1},
        ),
        ("Example Gilt Linker Fund", InstrumentKind.FUND, {AssetClass.UK_INDEX_LINKED_GILTS: 1}),
        ("Example Global Inflation-Linked Bond", InstrumentKind.ETF, {AssetClass.GLOBAL_BONDS: 1}),
        ("Example UK Gilts 0-5yr", InstrumentKind.ETF, {AssetClass.UK_GILTS: 1}),
        (
            "Example Fallen Angels High Yield Corp Bond",
            InstrumentKind.ETF,
            {AssetClass.CORPORATE_BONDS: 1},
        ),
        ("Example £ Corp Bd 1-5", InstrumentKind.ETF, {AssetClass.CORPORATE_BONDS: 1}),
        (
            "Example Global Aggregate Bond GBP Hedged",
            InstrumentKind.ETF,
            {AssetClass.GLOBAL_BONDS: 1},
        ),
        ("Example US Treasury 7-10yr", InstrumentKind.ETF, {AssetClass.GLOBAL_BONDS: 1}),
        ("Example Global REIT", InstrumentKind.ETF, {AssetClass.PROPERTY: 1}),
        ("Example Sterling Overnight Return", InstrumentKind.ETF, {AssetClass.CASH: 1}),
        ("Example Ultrashort Bond", InstrumentKind.ETF, {AssetClass.GLOBAL_BONDS: 1}),
        ("Example Money Market Fund", InstrumentKind.FUND, {AssetClass.CASH: 1}),
        ("Example Emerging Markets IMI", InstrumentKind.ETF, {AssetClass.EM_EQUITY: 1}),
        ("Example FTSE 250", InstrumentKind.ETF, {AssetClass.UK_EQUITY: 1}),
        ("Example FTSE All-Share Index", InstrumentKind.FUND, {AssetClass.UK_EQUITY: 1}),
        (
            "Example Nasdaq US Biotech ETF USD Acc",
            InstrumentKind.ETF,
            {AssetClass.GLOBAL_EQUITY: 1},
        ),
        ("Example Goldman Growth Fund", InstrumentKind.FUND, {AssetClass.GLOBAL_EQUITY: 1}),
        # File-only instruments have kind "other" unless the name says ETF: the name decides.
        ("Example Closed Fund Acc GBP", InstrumentKind.OTHER, {AssetClass.GLOBAL_EQUITY: 1}),
        ("Example Structured Note", InstrumentKind.OTHER, {AssetClass.OTHER: 1}),
    ],
)
def test_guesses_the_asset_class_from_the_name(
    name: str, kind: InstrumentKind, expected: dict[AssetClass, int]
) -> None:
    assert asset_guess.guess(name, kind) == {c: Decimal(w) for c, w in expected.items()}


def test_all_world_funds_split_like_the_catalogue() -> None:
    split = asset_guess.guess("Example FTSE All-World UCITS ETF", InstrumentKind.ETF)
    assert split == {AssetClass.GLOBAL_EQUITY: Decimal("0.9"), AssetClass.EM_EQUITY: Decimal("0.1")}
    assert asset_guess.guess("Example MSCI ACWI", InstrumentKind.ETF) == split
    # The first matching rule wins: an "ultrashort bond" fund is a bond fund.
    assert asset_guess.guess("Example Ultra Short Duration", InstrumentKind.ETF) == {
        AssetClass.CASH: Decimal(1)
    }
