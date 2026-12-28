import type {
  AnchorIn,
  AnchorKind,
  Frequency,
  MarketPreset,
  Person,
  PotWrapper,
  StreamIn,
  StreamKind,
  TaxFreeCash,
} from "@fireplan/api-client";
import { useEffect, useState } from "react";

import { formatMoney, fractionToPercent, roundDecimal } from "./money";

export const STREAM_KIND_LABELS: Record<StreamKind, string> = {
  employment: "Salary / employment",
  state_pension: "State Pension",
  db_pension: "DB (final salary) pension",
  annuity: "Annuity",
  rental: "Rental income",
  other_income: "Other income",
  one_off: "One-off (inheritance, house sale, big expense)",
  contribution: "Contribution (into a pot)",
};

export const STREAM_KIND_ORDER: StreamKind[] = [
  "employment",
  "contribution",
  "state_pension",
  "db_pension",
  "annuity",
  "rental",
  "other_income",
  "one_off",
];

export const POT_WRAPPER_LABELS: Record<PotWrapper, string> = {
  pension: "Pension",
  isa: "ISA",
  lisa: "Lifetime ISA",
  gia: "General account",
  cash: "Cash",
};

export const POT_WRAPPER_ORDER: PotWrapper[] = ["pension", "isa", "lisa", "gia", "cash"];

export const FREQUENCY_LABELS: Record<Frequency, string> = {
  monthly: "per month",
  annual: "per year",
  once: "once",
};

export const ANCHOR_KIND_LABELS: Record<AnchorKind, string> = {
  date: "On a date",
  age: "At an age",
  retirement: "At retirement",
  state_pension_age: "At State Pension age",
  pension_access: "At pension access age",
};

export const PRESET_LABELS: Record<MarketPreset, string> = {
  cautious: "Cautious",
  average: "Average",
  optimistic: "Optimistic",
};

export const PRESET_DESCRIPTIONS: Record<MarketPreset, string> = {
  cautious:
    "Lower returns (−1 pp), no triple lock, 2.5% inflation. If this plan works, you're very likely fine.",
  average:
    "Long-run historical averages and current forward estimates. A realistic central projection.",
  optimistic:
    "Higher returns (+1 pp). A stretch target — don't rely on this alone.",
};

export const TAX_FREE_CASH_LABELS: Record<TaxFreeCash, string> = {
  ufpls: "With each withdrawal (UFPLS)",
  upfront: "Up front at retirement",
};

export function clampStep(value: number, min: number, max: number, step: number): number {
  const snapped = Math.round((value - min) / step) * step + min;
  return Math.min(max, Math.max(min, snapped));
}

/** 787 -> "65y 7m", 780 -> "65". */
export function formatAgeMonths(months: number | null | undefined): string {
  if (months === null || months === undefined) return "—";
  const years = Math.floor(months / 12);
  const rest = months % 12;
  return rest ? `${years}y ${rest}m` : `${years}`;
}

/** Whole months between a date of birth and today (the age the planner starts from). */
export function ageMonthsNow(dateOfBirth: string, now: Date = new Date()): number {
  const [y, m, d] = dateOfBirth.split("-").map(Number);
  let months = (now.getFullYear() - (y ?? 0)) * 12 + (now.getMonth() + 1 - (m ?? 1));
  if (now.getDate() < (d ?? 1)) months -= 1;
  return Math.max(0, months);
}

/** "0.9123" -> "91%" (or "91.2%" with places=1). */
export function formatPercent(fraction: string | null | undefined, places = 0): string {
  if (fraction === null || fraction === undefined) return "—";
  return `${roundDecimal(fractionToPercent(fraction), places)}%`;
}

/** "65.4167" -> "65" (ages in years from the API). */
export function formatAgeYears(years: string | null | undefined): string {
  if (years === null || years === undefined) return "—";
  return roundDecimal(years, 0);
}

export function personName(people: Person[] | undefined, id: string | null | undefined): string {
  if (!people?.length) return "";
  const person = id ? people.find((p) => p.id === id) : people.find((p) => p.is_primary) ?? people[0];
  return person?.name ?? "Unknown person";
}

export function primaryPerson(people: Person[] | undefined): Person | undefined {
  return people?.find((p) => p.is_primary) ?? people?.[0];
}

export function describeAnchor(anchor: AnchorIn | null | undefined, people: Person[] | undefined, fallback: string) {
  if (!anchor) return fallback;
  const who = anchor.person_id ? personName(people, anchor.person_id) : "";
  const whose = who ? `${who}'s ` : "";
  switch (anchor.kind) {
    case "date":
      return anchor.on ?? "a date";
    case "age":
      return `${whose || ""}age ${anchor.years ?? 0}${anchor.months ? `y ${anchor.months}m` : ""}`;
    case "retirement":
      return `${whose}retirement`;
    case "state_pension_age":
      return `${whose}State Pension age`;
    case "pension_access":
      return `${whose}pension access age`;
  }
}

export function describeStream(stream: StreamIn, people: Person[] | undefined): string {
  const freq = stream.kind === "one_off" ? "" : ` ${FREQUENCY_LABELS[stream.frequency ?? "monthly"]}`;
  const parts = [`${formatMoney(stream.amount, "GBP", 0)}${freq}`, personName(people, stream.person_id)];
  if (stream.kind === "one_off") {
    parts.push(describeAnchor(stream.start, people, "now"));
  } else {
    parts.push(`${describeAnchor(stream.start, people, "now")} → ${describeAnchor(stream.end, people, "for life")}`);
  }
  if (stream.target_wrapper) parts.push(`into ${POT_WRAPPER_LABELS[stream.target_wrapper]}`);
  if (stream.taxable === false) parts.push("tax-free");
  return parts.filter(Boolean).join(" · ");
}

/** The value after it has stopped changing for `delay` ms. */
export function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}
