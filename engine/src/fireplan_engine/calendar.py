"""Calendar and anchor resolution for the simulation."""

from __future__ import annotations

import calendar
from datetime import date

import numpy as np
import numpy.typing as npt

from fireplan_engine.jurisdiction.base import Jurisdiction, YearRules
from fireplan_engine.model import Anchor, AnchorKind, PlanInput, TaxRegion


def add_months(d: date, months: int) -> date:
    idx = d.year * 12 + (d.month - 1) + months
    y, m = divmod(idx, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def add_years(d: date, years: int) -> date:
    return add_months(d, years * 12)


def month_index(start: date, d: date) -> int:
    return (d.year - start.year) * 12 + (d.month - start.month)


def age_years(birth: date, on: date) -> float:
    months = (on.year - birth.year) * 12 + (on.month - birth.month)
    if on.day < birth.day:
        months -= 1
    return months / 12.0


class Calendar:
    """Maps the plan's month grid to dates, tax years, ages and jurisdiction rules."""

    def __init__(self, plan: PlanInput, jurisdiction: Jurisdiction) -> None:
        self.plan = plan
        self.jur = jurisdiction
        self.start = plan.start
        self.cpi = plan.settings.cpi
        self.people = {p.id: p for p in plan.people}
        self.primary_id = plan.primary_person_id
        self.primary = self.people[self.primary_id]
        youngest = max(plan.people, key=lambda p: p.birth_date)
        horizon = add_months(youngest.birth_date, plan.settings.horizon_age_years * 12)
        self.n_months = max(1, month_index(self.start, horizon))
        self.base_tax_year = self.tax_year_of(add_months(self.start, 0))
        self.tax_year_of_month: npt.NDArray[np.int64] = np.array(
            [self.tax_year_of(add_months(self.start, m)) for m in range(self.n_months)],
            dtype=np.int64,
        )
        first: dict[int, int] = {}
        end: dict[int, int] = {}
        for m, ty in enumerate(self.tax_year_of_month.tolist()):
            first.setdefault(ty, m)
            end[ty] = m + 1
        self.first_month_of_year = first
        # Months of a tax year are contiguous on the grid: [first, end).
        self.month_range_of_year = {ty: (first[ty], end[ty]) for ty in first}
        self.tax_years = sorted(first)
        self._rules: dict[tuple[TaxRegion, int], YearRules] = {}
        self._ages: dict[str, npt.NDArray[np.float64]] = {}

    def ages(self, person_id: str) -> npt.NDArray[np.float64]:
        """Age in years of `person_id` at every month of the grid (cached)."""
        arr = self._ages.get(person_id)
        if arr is None:
            birth = self.people[person_id].birth_date
            arr = np.array(
                [age_years(birth, add_months(self.start, m)) for m in range(self.n_months)],
                dtype=np.float64,
            )
            self._ages[person_id] = arr
        return arr

    def tax_year_of(self, d: date) -> int:
        y = d.year if d.month >= self.jur.tax_year_first_month else d.year - 1
        return y

    def date_of(self, month: int) -> date:
        return add_months(self.start, month)

    def month_of(self, d: date) -> int:
        """Month index, clamped to the simulation grid (past dates are month 0)."""
        return max(0, min(self.n_months - 1, month_index(self.start, d)))

    def age(self, person_id: str, month: int) -> float:
        if 0 <= month < self.n_months:
            return float(self.ages(person_id)[month])
        return age_years(self.people[person_id].birth_date, self.date_of(month))

    def age_months(self, person_id: str, month: int) -> int:
        person = self.people[person_id]
        on = self.date_of(month)
        n = (on.year - person.birth_date.year) * 12 + (on.month - person.birth_date.month)
        return n - (1 if on.day < person.birth_date.day else 0)

    def rules(self, person_id: str, tax_year: int) -> YearRules:
        region = self.people[person_id].tax_region
        key = (region, tax_year)
        r = self._rules.get(key)
        if r is None:
            r = self.jur.year_rules(region, tax_year, self.base_tax_year, self.cpi)
            self._rules[key] = r
        return r

    # --- anchors ---------------------------------------------------------------------------

    def resolve_anchor(self, anchor: Anchor | None, default: int, retirement_month: int) -> int:
        if anchor is None:
            return default
        kind = anchor.kind
        if kind == AnchorKind.DATE:
            assert anchor.on is not None
            return self.month_of(anchor.on)
        pid = anchor.person_id or self.primary_id
        person = self.people[pid]
        if kind == AnchorKind.AGE:
            d = add_months(person.birth_date, anchor.years * 12 + anchor.months)
            return self.month_of(d)
        if kind == AnchorKind.RETIREMENT:
            if pid == self.primary_id:
                return retirement_month
            if self.plan.settings.linked_retirement:
                return retirement_month
            if person.retirement_age_months is None:
                return 0
            return self.month_of(add_months(person.birth_date, person.retirement_age_months))
        if kind == AnchorKind.STATE_PENSION_AGE:
            return self.month_of(self.jur.state_pension_date(person.birth_date))
        if kind == AnchorKind.PENSION_ACCESS:
            return self.month_of(self.jur.pension_access_date(person.birth_date))
        return default
