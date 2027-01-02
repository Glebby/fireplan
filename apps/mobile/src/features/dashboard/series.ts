import type { ReturnPeriod, SeriesPoint } from "@fireplan/api-client";

import { formatNumber, fractionToPercent, isDecimal, isNegative } from "@/lib/money";

export type ChartRange = ReturnPeriod;

export const RANGE_OPTIONS: { value: ChartRange; label: string }[] = [
  { value: "ytd", label: "YTD" },
  { value: "1y", label: "1Y" },
  { value: "3y", label: "3Y" },
  { value: "5y", label: "5Y" },
  { value: "all", label: "All" },
];

export const PERIOD_LABELS: Record<ReturnPeriod, string> = {
  ytd: "Year to date",
  "1y": "1 year",
  "3y": "3 years",
  "5y": "5 years",
  all: "Since start",
};

function iso(y: number, m: number, d: number): string {
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

/** First day shown for a chart range ending `today` (YYYY-MM-DD); undefined = everything. */
export function rangeStart(range: ChartRange, today: string): string | undefined {
  const [y = 0, m = 1, d = 1] = today.split("-").map(Number);
  switch (range) {
    case "all":
      return undefined;
    case "ytd":
      return iso(y, 1, 1);
    default: {
      const years = Number(range.slice(0, -1));
      // 29 February falls back to the 28th, as on the server.
      const day = m === 2 && d === 29 ? 28 : d;
      return iso(y - years, m, day);
    }
  }
}

/**
 * At most `max` points for drawing: every k-th point, always keeping the first and the last so
 * the chart starts and ends on real values.
 */
export function thin<T>(points: T[], max: number): T[] {
  if (points.length <= max || max < 2) return points;
  const step = (points.length - 1) / (max - 1);
  const out: T[] = [];
  for (let i = 0; i < max; i += 1) {
    out.push(points[Math.round(i * step)] as T);
  }
  return out;
}

/** Chart coordinates: the only floats in the app (ADR 0010). */
export function chartValue(value: string): number {
  return Number(value);
}

export interface ChartPoint {
  day: string;
  value: number;
  contributions: number;
  raw: SeriesPoint;
}

export function toChartPoints(points: SeriesPoint[], max = 240): ChartPoint[] {
  return thin(points, max).map((p) => ({
    day: p.day,
    value: chartValue(p.value),
    contributions: chartValue(p.net_contributions),
    raw: p,
  }));
}

/** "0.054321" -> "+5.4%", "-0.1" -> "-10.0%", null -> "—". */
export function formatRate(rate: string | null | undefined, places = 1): string {
  if (rate === null || rate === undefined || !isDecimal(rate)) return "—";
  const text = `${formatNumber(fractionToPercent(rate), places)}%`;
  if (isNegative(rate)) return text;
  return /^0(\.0*)?%$/.test(text) ? text : `+${text}`;
}

export interface AxisBounds {
  /** Bottom of the axis. */
  offset: number;
  /** Axis span above the offset (top = offset + span). */
  span: number;
}

/** Sections of one round step each; when the axis crosses zero, some of them sit below it. */
export function axisSections(axis: AxisBounds, sections = 4): { step: number; above: number; below: number } {
  const step = axis.span / sections;
  const below = axis.offset < 0 ? Math.round(-axis.offset / step) : 0;
  return { step, above: sections - below, below };
}

function niceStep(rough: number): number {
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const residual = rough / magnitude;
  const nice = residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 2.5 ? 2.5 : residual <= 5 ? 5 : 10;
  return nice * magnitude;
}

/**
 * A y axis of `sections` equal, round steps around the data, so a slowly rising line isn't
 * squashed against a zero baseline. The axis starts at zero when the data is close to it.
 */
export function axisBounds(values: number[], sections = 4): AxisBounds {
  const finite = values.filter(Number.isFinite);
  if (finite.length === 0) return { offset: 0, span: 1 };
  let lo = Math.min(...finite);
  let hi = Math.max(...finite);
  if (lo >= 0 && lo < (hi - lo) * 0.5) lo = 0; // near zero: show the baseline
  if (hi === lo) hi = lo === 0 ? 1 : lo + Math.abs(lo) * 0.1;
  // Keep at least one section above zero, so the chart always has a top half to draw.
  if (hi <= 0) hi = (hi - lo) * 0.1;
  let step = niceStep((hi - lo) / sections);
  let offset = Math.floor(lo / step) * step;
  // Rounding the bottom down can push the top out of range: widen the step until it fits.
  while (offset + step * sections < hi) {
    step = niceStep(step * 1.01);
    offset = Math.floor(lo / step) * step;
  }
  return { offset, span: step * sections };
}

/** Compact axis labels: 1234567 -> "1.2m", 45000 -> "45k". */
export function compactAmount(value: number, symbol = ""): string {
  const abs = Math.abs(value);
  const sign = value < 0 ? "-" : "";
  if (abs >= 1_000_000) return `${sign}${symbol}${(abs / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1)}m`;
  if (abs >= 1_000) return `${sign}${symbol}${(abs / 1_000).toFixed(abs >= 10_000 ? 0 : 1)}k`;
  return `${sign}${symbol}${abs.toFixed(0)}`;
}
