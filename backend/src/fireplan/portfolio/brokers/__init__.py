"""Broker-specific import formats. Each module exposes `matches(headers)` and
`parse(headers, rows, preamble) -> list[ParsedRow]`, producing the same normalised row data as the
generic CSV parser (or, for holdings snapshots, `snapshot` rows: see `fireplan.portfolio.snapshot`).
`preamble` holds the lines before the header (some exports, e.g. HL's, start with account details,
dates and totals)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from fireplan.models import ProviderIntegration
from fireplan.portfolio.brokers import ajbell, ajbell_portfolio, hl, hl_portfolio
from fireplan.portfolio.importing import (
    ImportSource,
    ParsedRow,
    read_rows,
    split_table,
)

Parser = Callable[
    [Sequence[str], Sequence[Sequence[str]], Sequence[Sequence[str]]], list[ParsedRow]
]

# How far down the file a broker export's header may be (after its preamble lines).
MAX_PREAMBLE_ROWS = 30


@dataclass(frozen=True)
class BrokerFormat:
    matches: Callable[[Sequence[str]], bool]
    parse: Parser


FORMATS: dict[ImportSource, BrokerFormat] = {
    ImportSource.AJBELL: BrokerFormat(ajbell.matches, ajbell.parse),
    ImportSource.AJBELL_PORTFOLIO: BrokerFormat(ajbell_portfolio.matches, ajbell_portfolio.parse),
    ImportSource.HL: BrokerFormat(hl.matches, hl.parse),
    ImportSource.HL_PORTFOLIO: BrokerFormat(hl_portfolio.matches, hl_portfolio.parse),
}


def detect(headers: Sequence[str]) -> ImportSource:
    """The broker format whose header matches, else the generic CSV importer."""
    for source, fmt in FORMATS.items():
        if fmt.matches(headers):
            return source
    return ImportSource.GENERIC_CSV


@dataclass(frozen=True)
class Table:
    source: ImportSource  # detected, or the one asked for
    preamble: list[list[str]]
    headers: list[str]
    rows: list[list[str]]


# The formats of each broker integration (a provider's `integration`, ADR 0008).
INTEGRATION_FORMATS: dict[ProviderIntegration, tuple[ImportSource, ...]] = {
    ProviderIntegration.AJBELL: (ImportSource.AJBELL, ImportSource.AJBELL_PORTFOLIO),
    ProviderIntegration.HL: (ImportSource.HL, ImportSource.HL_PORTFOLIO),
}


def _candidates(
    source: ImportSource | None, prefer: ProviderIntegration | None
) -> dict[ImportSource, BrokerFormat]:
    if source is not None:
        return {source: FORMATS[source]} if source in FORMATS else {}
    first = INTEGRATION_FORMATS.get(prefer, ()) if prefer else ()
    return {s: FORMATS[s] for s in (*first, *(s for s in FORMATS if s not in first))}


def locate(
    rows: Sequence[Sequence[str]],
    source: ImportSource | None = None,
    prefer: ProviderIntegration | None = None,
) -> Table:
    """Finds the header: the first of the top rows that a broker format (`source`, else any)
    recognises. Otherwise the first row is the header (generic CSV). When detecting, the formats
    of `prefer` (the account's broker) are tried first."""
    wanted = _candidates(source, prefer)
    for i, row in enumerate(rows[:MAX_PREAMBLE_ROWS]):
        headers = [c.strip() for c in row]
        for found, fmt in wanted.items():
            if fmt.matches(headers):
                return Table(found, *split_table(rows, i))
    return Table(source or ImportSource.GENERIC_CSV, *split_table(rows))


def read_table(
    raw: bytes, source: ImportSource | None = None, prefer: ProviderIntegration | None = None
) -> Table:
    """Reads an upload: rows, then the header (see `locate`)."""
    return locate(read_rows(raw), source, prefer)
