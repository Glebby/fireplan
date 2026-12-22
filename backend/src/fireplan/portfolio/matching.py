"""Suggests instruments for an import's unmapped name (brokers that give no ISIN or ticker).

Suggestions only: the user confirms every mapping (ADR 0008). The score is a rough 0-100 blend of
token overlap and string similarity, with share-class (Acc/Dist) and line-currency checks.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

_SYNONYMS = {
    "accumulating": "acc",
    "accumulation": "acc",
    "dist": "dist",
    "distributing": "dist",
    "distribution": "dist",
    "inc": "dist",
    "income": "dist",
}
_NOISE = frozenset(
    {"ucits", "etf", "the", "fund", "plc", "shares", "share", "class", "units", "unit"}
)
_CURRENCIES = frozenset({"gbp", "gbx", "usd", "eur", "chf", "jpy"})
_STERLING = frozenset({"GBP", "GBX"})
MIN_SCORE = 40
MAX_SUGGESTIONS = 3


@dataclass(frozen=True)
class Candidate:
    name: str
    currency: str | None  # None: not known (an online listing before its currency is resolved)
    isin: str | None = None
    instrument_id: uuid.UUID | None = None  # a household instrument ...
    catalogue_ticker: str | None = None  # ... or a catalogue line not yet in the household


@dataclass(frozen=True)
class Suggestion:
    candidate: Candidate
    score: int


def tokens(name: str) -> list[str]:
    words = re.findall(r"[a-z0-9&%]+", name.lower().replace("$", " usd "))
    return [_SYNONYMS.get(w, w) for w in words if w not in _NOISE]


def split_line_currency(name: str) -> tuple[list[str], str | None]:
    """AJ Bell-style names end with the line's currency ("... USD Acc GBP")."""
    toks = tokens(name)
    if len(toks) > 1 and toks[-1] in _CURRENCIES:
        return toks[:-1], toks[-1].upper()
    return toks, None


def _compatible(a: str, b: str) -> bool:
    return a == b or (a in _STERLING and b in _STERLING)


def weights(candidates: Sequence[Candidate]) -> dict[str, float]:
    """Inverse document frequency of each token across the candidates: issuer names and share
    classes ("ishares", "acc") weigh little, distinctive words ("robotics", "japan") a lot."""
    df: Counter[str] = Counter()
    for c in candidates:
        df.update(set(tokens(c.name)))
    n = max(len(candidates), 1)
    return {t: math.log(1 + n / k) for t, k in df.items()}


def score(name: str, candidate: Candidate, idf: Mapping[str, float] | None = None) -> int:
    mine, line_currency = split_line_currency(name)
    theirs = tokens(candidate.name)
    a = {t for t in mine if t not in _CURRENCIES}
    b = {t for t in theirs if t not in _CURRENCIES}
    if not a or not b:
        return 0
    unseen = max(idf.values(), default=1.0) if idf else 1.0

    def w(group: set[str]) -> float:
        return sum((idf or {}).get(t, unseen) for t in group)

    jaccard = w(a & b) / w(a | b)
    ratio = SequenceMatcher(None, " ".join(mine), " ".join(theirs)).ratio()
    value = 0.8 * jaccard + 0.2 * ratio
    share_classes = {"acc", "dist"}
    if (a & share_classes) and (b & share_classes) and not (a & b & share_classes):
        value *= 0.6  # Acc vs Dist: a different share class
    if line_currency and candidate.currency:
        if _compatible(line_currency, candidate.currency):
            value += 0.05
        else:
            value *= 0.7
    return max(0, min(100, round(value * 100)))


def suggest(name: str, candidates: Sequence[Candidate]) -> list[Suggestion]:
    idf = weights(candidates)
    scored = [Suggestion(c, score(name, c, idf)) for c in candidates]
    scored = [s for s in scored if s.score >= MIN_SCORE]
    # Best first; household instruments before catalogue lines on a tie.
    scored.sort(key=lambda s: (-s.score, s.candidate.instrument_id is None, s.candidate.name))
    return scored[:MAX_SUGGESTIONS]


def candidates(
    household: Sequence[tuple[uuid.UUID, str, str, str | None]],
    catalogue: Iterable[tuple[str, str, str, str]],
) -> list[Candidate]:
    """Household instruments (id, name, currency, isin) plus catalogue lines (ticker, name,
    currency, isin) the household doesn't have yet."""
    out = [
        Candidate(name, currency, isin, instrument_id=iid)
        for iid, name, currency, isin in household
    ]
    held = {(isin, currency) for _, _, currency, isin in household if isin}
    out += [
        Candidate(name, currency, isin, catalogue_ticker=ticker)
        for ticker, name, currency, isin in catalogue
        if (isin, currency) not in held
    ]
    return out
