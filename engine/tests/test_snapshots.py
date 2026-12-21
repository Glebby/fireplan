"""Fixed-seed snapshots of whole solves (decision 38).

Golden and property tests pin down individual rules; these catch any unintended change in what
the planner actually answers. If a change is intended (new rule, new assumptions), regenerate
and review the diff of `snapshots/solves.json`:

    FIREPLAN_UPDATE_SNAPSHOTS=1 uv run pytest engine/tests/test_snapshots.py

Values are compared with a small tolerance so that last-bit floating-point differences between
machines don't fail the test; solver answers on the £10 / one-month grid must match exactly.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fireplan_engine.model import (
    Person,
    PlanInput,
    PlanSettings,
    Pot,
    PotWrapper,
    SpendingProfile,
    Survivor,
)
from fireplan_engine.presets import build_market
from fireplan_engine.results import SolveResult
from fireplan_engine.solver import solve
from plans import rich_plan

SNAPSHOT = Path(__file__).parent / "snapshots" / "solves.json"
UPDATE = os.environ.get("FIREPLAN_UPDATE_SNAPSHOTS") == "1"
N_PATHS = 1000


def _single() -> PlanInput:
    alloc = {"global_equity": 0.8, "global_bonds": 0.2}
    return PlanInput(
        start=date(2027, 1, 1),
        people=(Person("p1", date(1982, 9, 1)),),
        primary_person_id="p1",
        pots=(
            Pot("p1:sipp", "p1", PotWrapper.PENSION, 280_000.0, alloc, fee_rate=0.004),
            Pot("p1:isa", "p1", PotWrapper.ISA, 160_000.0, alloc, fee_rate=0.004),
        ),
        streams=(),
        spending=SpendingProfile(),
        market=build_market("average"),
        settings=PlanSettings(n_paths=N_PATHS),
    )


def _couple_cautious() -> PlanInput:
    return rich_plan(
        market=build_market("cautious"),
        survivor=Survivor("p1", 82.0),
        settings=PlanSettings(n_paths=N_PATHS, legacy_floor=50_000.0),
    )


CASES: dict[str, Callable[[], SolveResult]] = {
    "single_spend_at_60": lambda: solve(
        _single(), "spend", retirement_age_years=60.0, n_paths=N_PATHS, sensitivities=False
    ),
    "single_age_for_2000": lambda: solve(
        _single(), "age", monthly_spend=2_000.0, n_paths=N_PATHS, sensitivities=False
    ),
    "couple_spend_at_60": lambda: solve(
        rich_plan(settings=PlanSettings(n_paths=N_PATHS)),
        "spend",
        retirement_age_years=60.0,
        n_paths=N_PATHS,
        sensitivities=False,
    ),
    "couple_cautious_survivor_floor_age_for_3000": lambda: solve(
        _couple_cautious(), "age", monthly_spend=3_000.0, n_paths=N_PATHS, sensitivities=False
    ),
    "couple_infeasible_with_levers": lambda: solve(
        rich_plan(settings=PlanSettings(n_paths=N_PATHS, max_retirement_age_years=62)),
        "age",
        monthly_spend=9_000.0,
        n_paths=N_PATHS,
        sensitivities=True,
    ),
}


def _r(x: float | None, places: int = 2) -> float | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(float(x), places)


def summarise(res: SolveResult) -> dict[str, Any]:
    out: dict[str, Any] = {
        "feasible": res.feasible,
        "monthly_spend": _r(res.monthly_spend),
        "retirement_age_years": _r(res.retirement_age_years, 4),
        "success_rate": _r(res.success_rate, 4),
        "deterministic_monthly_spend": _r(res.deterministic_monthly_spend),
        "deterministic_retirement_age_years": _r(res.deterministic_retirement_age_years, 4),
        "best_success_rate": _r(res.best_success_rate, 4),
        "best_monthly_spend": _r(res.best_monthly_spend),
        "best_retirement_age_years": _r(res.best_retirement_age_years, 4),
        "sensitivities": [
            {
                "label": s.label,
                "monthly_spend": _r(s.monthly_spend),
                "retirement_age_years": _r(s.retirement_age_years, 4),
                "success_rate": _r(s.success_rate, 4),
            }
            for s in res.sensitivities
        ],
    }
    ev = res.evaluation
    if ev is not None:
        out["evaluation"] = {
            "success_rate": _r(ev.success_rate, 4),
            "essentials_success_rate": _r(ev.essentials_success_rate, 4),
            "mean_legacy": _r(ev.mean_legacy),
            "median_legacy": _r(ev.median_legacy),
            "p10_legacy": _r(ev.p10_legacy),
            "deterministic_legacy": _r(ev.deterministic_legacy),
            "n_depleted": len(ev.depletion_ages),
            # Every fifth year keeps the file reviewable.
            "fan": (
                [
                    [p.tax_year, _r(a.value), _r(p.value), _r(b.value)]
                    for a, p, b in zip(
                        ev.fan.p10.years, ev.fan.p50.years, ev.fan.p90.years, strict=True
                    )
                ][::5]
                if ev.fan is not None
                else None
            ),
            "income": [
                {
                    "tax_year": row.tax_year,
                    "pension": _r(row.pension_drawdown),
                    "gia": _r(row.gia_drawdown),
                    "isa": _r(row.isa_drawdown),
                    "cash": _r(row.cash_drawdown),
                    "lisa": _r(row.lisa_drawdown),
                    "spending": _r(row.spending),
                    "tax": _r(row.tax),
                }
                for row in ev.income
            ][::5],
        }
    return out


# Exact for grid answers and flags; money within £1 or 1e-6 relative, rates within 1/N_PATHS.
EXACT = {
    "feasible",
    "monthly_spend",
    "retirement_age_years",
    "deterministic_monthly_spend",
    "deterministic_retirement_age_years",
    "best_monthly_spend",
    "best_retirement_age_years",
    "label",
    "tax_year",
    "n_depleted",
}
RATES = {"success_rate", "essentials_success_rate", "best_success_rate"}


def _assert_close(actual: Any, expected: Any, path: str) -> None:
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and actual.keys() == expected.keys(), path
        for k in expected:
            _assert_close(actual[k], expected[k], f"{path}.{k}")
        return
    if isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for i, (a, e) in enumerate(zip(actual, expected, strict=True)):
            _assert_close(a, e, f"{path}[{i}]")
        return
    leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
    if expected is None or isinstance(expected, bool | str) or leaf in EXACT:
        assert actual == expected, f"{path}: {actual!r} != {expected!r}"
    elif leaf in RATES:
        assert actual == pytest.approx(expected, abs=1.0 / N_PATHS + 1e-9), path
    else:
        assert actual == pytest.approx(expected, rel=1e-6, abs=1.0), path


@pytest.fixture(scope="module")
def snapshot() -> dict[str, Any]:
    if UPDATE or not SNAPSHOT.exists():
        return {}
    data: dict[str, Any] = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return data


_updated: dict[str, Any] = {}


@pytest.mark.parametrize("case", sorted(CASES))
def test_snapshot(case: str, snapshot: dict[str, Any]) -> None:
    actual = summarise(CASES[case]())
    if UPDATE:
        _updated[case] = actual
        SNAPSHOT.parent.mkdir(exist_ok=True)
        merged = {**(json.loads(SNAPSHOT.read_text("utf-8")) if SNAPSHOT.exists() else {})}
        merged.update(_updated)
        SNAPSHOT.write_text(
            json.dumps(dict(sorted(merged.items())), indent=1) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return
    assert case in snapshot, (
        f"no snapshot for {case!r}; run with FIREPLAN_UPDATE_SNAPSHOTS=1 and review the diff"
    )
    _assert_close(actual, snapshot[case], case)
