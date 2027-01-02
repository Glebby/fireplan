import type { IncomeMonth } from "@fireplan/api-client";

import { isNegative } from "@/lib/money";

import { chartValue } from "./series";

export const DIVIDEND_COLOR = "#0f766e"; // brand-700
export const INTEREST_COLOR = "#f59e0b"; // amber-500

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-01" -> "Dec 26"; with `long`, "December 2026"-style "Dec 2026". */
export function monthLabel(month: string, long = false): string {
  const [y = "", m = "1"] = month.split("-");
  const name = MONTHS[Number(m) - 1] ?? "";
  return long ? `${name} ${y}` : `${name} ${y.slice(2)}`;
}

export interface IncomeBar {
  month: string;
  label: string;
  dividends: number;
  interest: number;
}

/**
 * Bar heights (floats for drawing only, ADR 0010). The stack is as tall as the month's net
 * total (0 if that's negative), so a reversal in one part reduces the bar: dividends £10 and
 * interest -£2 draw as 8 of dividends.
 */
export function incomeBars(months: IncomeMonth[]): IncomeBar[] {
  return months.map((m) => {
    const dividends = isNegative(m.dividends) ? 0 : chartValue(m.dividends);
    const interest = isNegative(m.interest) ? 0 : chartValue(m.interest);
    const net = Math.max(0, chartValue(m.dividends) + chartValue(m.interest));
    const shownDividends = Math.min(dividends, net);
    return {
      month: m.month,
      label: monthLabel(m.month),
      dividends: shownDividends,
      interest: Math.min(interest, net - shownDividends),
    };
  });
}

/** Every how many bars to label the x axis, so labels (about `labelPx` wide) don't collide. */
export function labelEvery(slot: number, labelPx = 36): number {
  return slot >= labelPx ? 1 : Math.ceil(labelPx / Math.max(slot, 1));
}

/** True when there's nothing to draw: every month is zero (or only reversals). */
export function isEmptyIncome(months: IncomeMonth[]): boolean {
  return incomeBars(months).every((b) => b.dividends + b.interest === 0);
}
