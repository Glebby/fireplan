"""Guesses an instrument's asset-class split from its name (ADR 0009).

Used for instruments created from an online lookup or from an import file alone. The result is
stored as *guessed* (`instruments.allocation_guessed`) and flagged in the app until the user saves
an allocation. The first matching rule wins. S&P 500 and Nasdaq funds are global equity, as in the
catalogue (there is no US equity class; see docs/assumptions.md).
"""

from __future__ import annotations

import re
from decimal import Decimal

from fireplan.models import AssetClass, InstrumentKind
from fireplan.portfolio.catalogue import ALL_WORLD

Allocation = dict[AssetClass, Decimal]

_LINKED = re.compile(r"\b(index|inflation) linked\b|\blinkers?\b")
_GILT = re.compile(r"\bgilts?\b")

# (pattern, allocation), checked in order on the normalised name.
_RULES: tuple[tuple[re.Pattern[str], Allocation], ...] = (
    (re.compile(r"\bgold\b|\bsilver\b|\bcommodit"), {AssetClass.COMMODITIES: Decimal(1)}),
    # Index-linked gilts need both words; handled in `guess` before this table.
    (_GILT, {AssetClass.UK_GILTS: Decimal(1)}),
    (
        re.compile(r"\bcorporate\b|\bcorp\b|\bhigh yield\b|\bfallen angels?\b|\bcredit\b"),
        {AssetClass.CORPORATE_BONDS: Decimal(1)},
    ),
    (
        re.compile(r"\bbonds?\b|\baggregate\b|\btreasury\b|\btreasuries\b"),
        {AssetClass.GLOBAL_BONDS: Decimal(1)},
    ),
    (re.compile(r"\bproperty\b|\breal estate\b|\breits?\b"), {AssetClass.PROPERTY: Decimal(1)}),
    (re.compile(r"\bmoney market\b|\bovernight\b|\bultra ?short\b"), {AssetClass.CASH: Decimal(1)}),
    (re.compile(r"\bemerging\b"), {AssetClass.EM_EQUITY: Decimal(1)}),
    (re.compile(r"\ball world\b|\bacwi\b"), dict(ALL_WORLD)),
    (
        re.compile(r"\bftse (100|250|all share)\b|\buk equity\b"),
        {AssetClass.UK_EQUITY: Decimal(1)},
    ),
)

_EQUITY_KINDS = frozenset({InstrumentKind.ETF, InstrumentKind.FUND, InstrumentKind.STOCK})
# For file-only instruments, whose kind is only known when the name says ETF.
_EQUITY_WORDS = re.compile(r"\betfs?\b|\bfunds?\b|\bequity\b|\bequities\b")


def normalise(name: str) -> str:
    """Lower case, with hyphens, slashes and underscores as spaces ("All-World" = "all world")."""
    return " ".join(re.sub(r"[-_/]", " ", name.lower()).split())


def guess(name: str, kind: InstrumentKind) -> Allocation:
    text = normalise(name)
    if _GILT.search(text) and _LINKED.search(text):
        return {AssetClass.UK_INDEX_LINKED_GILTS: Decimal(1)}
    for pattern, allocation in _RULES:
        if pattern.search(text):
            return dict(allocation)
    if kind in _EQUITY_KINDS or _EQUITY_WORDS.search(text):
        return {AssetClass.GLOBAL_EQUITY: Decimal(1)}
    return {AssetClass.OTHER: Decimal(1)}
