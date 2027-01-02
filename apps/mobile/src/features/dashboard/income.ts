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

/** Bar heights (floats for drawing only, ADR 0010). A month's reversal below zero draws as 0. */
function height(value: string): number {
  return isNegative(value) ? 0 : chartValue(value);
}

export interface IncomeBar {
  month: string;
  label: string;
  dividends: number;
  interest: number;
}

export function incomeBars(months: IncomeMonth[]): IncomeBar[] {
  return months.map((m) => ({
    month: m.month,
    label: monthLabel(m.month),
    dividends: height(m.dividends),
    interest: height(m.interest),
  }));
}

/** True when there's nothing to draw: every month is zero (or only reversals). */
export function isEmptyIncome(months: IncomeMonth[]): boolean {
  return incomeBars(months).every((b) => b.dividends + b.interest === 0);
}
