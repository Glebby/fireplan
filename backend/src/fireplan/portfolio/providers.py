"""Built-in providers: the brokers fireplan has integrations for (ADR 0008).

Any other platform, bank or pension provider is a custom provider the household names itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from fireplan.models import ProviderIntegration


@dataclass(frozen=True)
class BuiltinProvider:
    name: str
    integration: ProviderIntegration
    # Other ways people write the name (compared normalised: lower case, letters and digits).
    aliases: tuple[str, ...] = ()


BUILTIN: tuple[BuiltinProvider, ...] = (
    BuiltinProvider("AJ Bell", ProviderIntegration.AJBELL, ("ajbellyouinvest", "ajbellinvest")),
    BuiltinProvider("Hargreaves Lansdown", ProviderIntegration.HL, ("hl",)),
    BuiltinProvider(
        "Interactive Brokers", ProviderIntegration.IBKR, ("ibkr", "interactivebrokersuk", "ib")
    ),
)


def normalise(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def match_builtin(name: str) -> BuiltinProvider | None:
    """The built-in provider a free-text name refers to, if any ("AJ Bell", "aj-bell", "IBKR")."""
    key = normalise(name)
    for builtin in BUILTIN:
        if key == normalise(builtin.name) or key in builtin.aliases:
            return builtin
    return None
