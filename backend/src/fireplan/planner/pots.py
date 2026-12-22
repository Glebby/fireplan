"""Aggregates the household's accounts into planner pots (one per person and tax wrapper)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from fireplan_engine import PotWrapper

from fireplan.models import Account, AccountKind, AssetClass, Wrapper
from fireplan.portfolio.holdings import replay
from fireplan.portfolio.service import HouseholdLedger, account_value

ZERO = Decimal(0)

# Account wrappers the planner treats as liquid pots. DB pensions are income streams and
# property (the home) is excluded from liquid assets (spec §5).
POT_WRAPPER: dict[Wrapper, PotWrapper] = {
    Wrapper.ISA: PotWrapper.ISA,
    Wrapper.LISA: PotWrapper.LISA,
    Wrapper.SIPP: PotWrapper.PENSION,
    Wrapper.WORKPLACE_DC: PotWrapper.PENSION,
    Wrapper.GIA: PotWrapper.GIA,
    Wrapper.CASH: PotWrapper.CASH,
    Wrapper.OTHER: PotWrapper.GIA,
}


@dataclass
class PotData:
    owner_person_id: uuid.UUID
    wrapper: PotWrapper
    value: Decimal = ZERO
    cost_basis: Decimal = ZERO
    # Money per asset class (not weights); `weights()` normalises.
    by_class: dict[AssetClass, Decimal] = field(default_factory=dict)
    account_ids: list[uuid.UUID] = field(default_factory=list)
    estimated: bool = False
    # Holds an instrument whose asset-class split was guessed from its name (ADR 0009).
    allocation_guessed: bool = False

    def weights(self) -> dict[AssetClass, Decimal]:
        total = sum((v for v in self.by_class.values() if v > 0), ZERO)
        if total <= 0:
            return {}
        return {c: v / total for c, v in self.by_class.items() if v > 0}


@dataclass(frozen=True)
class _AccountSnapshot:
    value: Decimal
    cost_basis: Decimal
    by_class: dict[AssetClass, Decimal]
    estimated: bool
    allocation_guessed: bool = False


def _ledger_account(ledger: HouseholdLedger, account: Account, on: date) -> _AccountSnapshot:
    valuer = ledger.valuer
    state = replay(ledger.transactions[account.id], valuer, until=on)
    by_class: dict[AssetClass, Decimal] = {}
    value = ZERO
    cost = ZERO
    estimated = bool(state.missing)
    guessed = False
    for iid, pos in state.positions.items():
        if not pos.quantity:
            continue
        units_value, est = valuer.units_value(iid, pos.quantity, on)
        if units_value is None:
            units_value, est = pos.cost_base, True
        estimated = estimated or est
        value += units_value
        cost += pos.cost_base
        instrument = ledger.instruments.get(iid)
        alloc = instrument.allocation if instrument is not None else []
        guessed = guessed or bool(instrument and instrument.allocation_guessed and units_value > 0)
        if alloc:
            for a in alloc:
                by_class[a.asset_class] = by_class.get(a.asset_class, ZERO) + units_value * a.weight
        else:
            by_class[AssetClass.OTHER] = by_class.get(AssetClass.OTHER, ZERO) + units_value
    for currency, amount in state.cash.items():
        if not amount:
            continue
        cash = valuer.to_base(amount, currency, on)
        if cash is None:
            estimated = True
            continue
        value += cash
        cost += cash
        by_class[AssetClass.CASH] = by_class.get(AssetClass.CASH, ZERO) + cash
    return _AccountSnapshot(value, cost, by_class, estimated, guessed)


def live_pots(
    ledger: HouseholdLedger,
    person_ids: Sequence[uuid.UUID],
    unpriced_allocation: Mapping[AssetClass, Decimal],
    on: date,
) -> list[PotData]:
    """Pots from the accounts marked `include_in_planner`, valued on `on` in base currency.

    Joint accounts (no owner) are split equally between the household's people. Manual
    accounts have no holdings, so they get `unpriced_allocation` (cash accounts: cash).
    """
    pots: dict[tuple[uuid.UUID, PotWrapper], PotData] = {}
    if not person_ids:
        return []
    for account in ledger.accounts:
        wrapper = POT_WRAPPER.get(account.wrapper)
        if wrapper is None or not account.include_in_planner:
            continue
        if account.kind is AccountKind.MANUAL:
            av = account_value(ledger, account, on)
            if av.value is None:
                continue
            alloc = (
                {AssetClass.CASH: Decimal(1)}
                if wrapper is PotWrapper.CASH
                else dict(unpriced_allocation)
            )
            snap = _AccountSnapshot(
                value=av.value,
                cost_basis=av.value,
                by_class={c: av.value * w for c, w in alloc.items()},
                estimated=av.estimated,
            )
        else:
            if not ledger.transactions[account.id]:
                continue
            snap = _ledger_account(ledger, account, on)
        owners = (
            [account.owner_person_id] if account.owner_person_id is not None else list(person_ids)
        )
        share = Decimal(1) / len(owners)
        for owner in owners:
            pot = pots.setdefault((owner, wrapper), PotData(owner, wrapper))
            pot.value += snap.value * share
            pot.cost_basis += snap.cost_basis * share
            for c, v in snap.by_class.items():
                pot.by_class[c] = pot.by_class.get(c, ZERO) + v * share
            pot.account_ids.append(account.id)
            pot.estimated = pot.estimated or snap.estimated
            pot.allocation_guessed = pot.allocation_guessed or snap.allocation_guessed
    out = []
    for pot in pots.values():
        if pot.value < 0:  # e.g. an overdrawn cash balance; the engine needs >= 0
            pot.value = ZERO
        out.append(pot)
    order = {w: i for i, w in enumerate(PotWrapper)}
    out.sort(key=lambda p: (person_ids.index(p.owner_person_id), order[p.wrapper]))
    return out
