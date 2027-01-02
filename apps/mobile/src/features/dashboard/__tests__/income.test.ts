import type { IncomeMonth } from "@fireplan/api-client";

import { incomeBars, isEmptyIncome, monthLabel } from "../income";

const month = (m: string, dividends: string, interest: string): IncomeMonth => ({
  month: m,
  dividends,
  interest,
  total: "0",
});

describe("income helpers", () => {
  it("labels months", () => {
    expect(monthLabel("2026-12-01")).toBe("Dec 26");
    expect(monthLabel("2027-01-01", true)).toBe("Jan 2027");
  });

  it("builds bars and draws reversals as zero", () => {
    expect(incomeBars([month("2026-01-01", "75.6", "-2")])).toEqual([
      { month: "2026-01-01", label: "Jan 26", dividends: 75.6, interest: 0 },
    ]);
  });

  it("knows when there's nothing to draw", () => {
    expect(isEmptyIncome([month("2026-01-01", "0", "0"), month("2026-02-01", "-1", "0")])).toBe(true);
    expect(isEmptyIncome([month("2026-01-01", "0", "0.01")])).toBe(false);
    expect(isEmptyIncome([])).toBe(true);
  });
});
