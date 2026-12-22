"""Broker-specific import formats. Each module exposes `matches(headers)` and
`parse(headers, rows) -> list[ParsedRow]`, producing the same normalised row data as the generic
CSV parser (or, for holdings snapshots, `snapshot` rows: see `fireplan.portfolio.snapshot`)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from fireplan.portfolio.brokers import ajbell, ajbell_portfolio
from fireplan.portfolio.importing import ImportSource, ParsedRow

Parser = Callable[[Sequence[str], Sequence[Sequence[str]]], list[ParsedRow]]


@dataclass(frozen=True)
class BrokerFormat:
    matches: Callable[[Sequence[str]], bool]
    parse: Parser


FORMATS: dict[ImportSource, BrokerFormat] = {
    ImportSource.AJBELL: BrokerFormat(ajbell.matches, ajbell.parse),
    ImportSource.AJBELL_PORTFOLIO: BrokerFormat(ajbell_portfolio.matches, ajbell_portfolio.parse),
}


def detect(headers: Sequence[str]) -> ImportSource:
    """The broker format whose header matches, else the generic CSV importer."""
    for source, fmt in FORMATS.items():
        if fmt.matches(headers):
            return source
    return ImportSource.GENERIC_CSV
