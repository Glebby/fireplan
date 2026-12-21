"""Shared test plans (fictional people and amounts)."""

from __future__ import annotations

from datetime import date

from fireplan_engine.model import (
    Anchor,
    CareBump,
    Frequency,
    Person,
    PlanInput,
    PlanSettings,
    Pot,
    PotWrapper,
    SpendingPhase,
    SpendingProfile,
    Stream,
    StreamKind,
)
from fireplan_engine.presets import build_market

EQ = {"global_equity": 0.7, "uk_gilts": 0.3}


def rich_plan(**overrides: object) -> PlanInput:
    """Two people, every wrapper, salary, contributions, DB + State Pension, one-offs."""
    p1, p2 = Person("p1", date(1975, 6, 1)), Person("p2", date(1978, 2, 1))
    values: dict[str, object] = dict(
        start=date(2027, 1, 1),
        people=(p1, p2),
        primary_person_id="p1",
        pots=(
            Pot("p1:sipp", "p1", PotWrapper.PENSION, 350_000.0, EQ, fee_rate=0.004),
            Pot("p2:isa", "p2", PotWrapper.ISA, 40_000.0, EQ, fee_rate=0.004),
            Pot("p1:isa", "p1", PotWrapper.ISA, 120_000.0, EQ, fee_rate=0.004),
            Pot("p1:gia", "p1", PotWrapper.GIA, 90_000.0, EQ, cost_basis=50_000.0, fee_rate=0.004),
            Pot("p2:sipp", "p2", PotWrapper.PENSION, 150_000.0, EQ, fee_rate=0.004),
            Pot("p2:lisa", "p2", PotWrapper.LISA, 30_000.0, EQ, fee_rate=0.004),
            Pot("p2:cash", "p2", PotWrapper.CASH, 25_000.0, {}),
        ),
        streams=(
            Stream(
                "sal",
                StreamKind.EMPLOYMENT,
                5_000.0,
                person_id="p1",
                end=Anchor.retirement("p1"),
            ),
            Stream(
                "con",
                StreamKind.CONTRIBUTION,
                800.0,
                person_id="p1",
                end=Anchor.retirement("p1"),
                target_pot_id="p1:sipp",
            ),
            Stream(
                "db",
                StreamKind.DB_PENSION,
                6_000.0,
                frequency=Frequency.ANNUAL,
                person_id="p2",
                start=Anchor.age("p2", 62),
                survivor_fraction=0.5,
            ),
            Stream(
                "sp",
                StreamKind.STATE_PENSION,
                11_900.0,
                frequency=Frequency.ANNUAL,
                person_id="p1",
                start=Anchor.age("p1", 67),
            ),
            Stream(
                "car",
                StreamKind.ONE_OFF,
                -25_000.0,
                start=Anchor.age("p1", 64),
            ),
            Stream(
                "inherit",
                StreamKind.ONE_OFF,
                60_000.0,
                start=Anchor.age("p1", 70),
                target_pot_id="p1:isa",
            ),
        ),
        spending=SpendingProfile(
            phases=(SpendingPhase(0.0, 1.0), SpendingPhase(75.0, 0.8), SpendingPhase(85.0, 0.7)),
            care=CareBump(88.0, 3.0, 0.5),
            essential_monthly=1_500.0,
        ),
        market=build_market("average"),
        settings=PlanSettings(n_paths=300, horizon_age_years=95),
    )
    values.update(overrides)
    return PlanInput(**values)  # type: ignore[arg-type]
