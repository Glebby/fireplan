"""Jurisdiction interface and the UK implementation."""

from fireplan_engine.jurisdiction.base import (
    CapitalGainsRules,
    Jurisdiction,
    Schedule,
    YearRules,
)
from fireplan_engine.jurisdiction.uk import UK, UK_2026_27, UKParameters

__all__ = [
    "UK",
    "UK_2026_27",
    "CapitalGainsRules",
    "Jurisdiction",
    "Schedule",
    "UKParameters",
    "YearRules",
]
