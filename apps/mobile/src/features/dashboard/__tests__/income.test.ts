import type { IncomeMonth } from "@fireplan/api-client";

import { incomeBars, isEmptyIncome, labelEvery, monthLabel } from "../income";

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

  it("builds bars", () => {
    expect(incomeBars([month("2026-01-01", "75.6", "3")])).toEqual([
      { month: "2026-01-01", label: "Jan 26", dividends: 75.6, interest: 3 },
    ]);
  });

  it("draws a mixed-sign month at its net total", () => {
    const [bar] = incomeBars([month("2026-01-01", "10", "-2")]);
    expect(bar?.dividends).toBe(8);
    expect(bar?.interest).toBe(0);
    const [other] = incomeBars([month("2026-01-01", "-3", "5")]);
    expect((other?.dividends ?? 0) + (other?.interest ?? 0)).toBe(2);
    const [net] = incomeBars([month("2026-01-01", "2", "-5")]);
    expect((net?.dividends ?? 0) + (net?.interest ?? 0)).toBe(0);
  });

  it("thins x labels on narrow charts", () => {
    expect(labelEvery(40)).toBe(1);
    expect(labelEvery(18)).toBe(2);
    expect(labelEvery(10)).toBe(4);
  });

  it("knows when there's nothing to draw", () => {
    expect(isEmptyIncome([month("2026-01-01", "0", "0"), month("2026-02-01", "-1", "0")])).toBe(true);
    expect(isEmptyIncome([month("2026-01-01", "0", "0.01")])).toBe(false);
    expect(isEmptyIncome([])).toBe(true);
  });
});
