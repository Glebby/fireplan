import type { Account, AllocationSlice, AssetClass, Person, Wrapper } from "@fireplan/api-client";

import { ASSET_CLASS_LABELS, WRAPPER_LABELS } from "@/lib/labels";
import { formatNumber, fractionToPercent, isDecimal, isNegative } from "@/lib/money";

export type AllocationGroup = "asset_class" | "wrapper" | "owner" | "provider" | "currency";

export const GROUP_OPTIONS: { value: AllocationGroup; label: string }[] = [
  { value: "asset_class", label: "Asset class" },
  { value: "wrapper", label: "Wrapper" },
  { value: "owner", label: "Owner" },
  { value: "provider", label: "Provider" },
  { value: "currency", label: "Currency" },
];

/** Manual accounts other than cash and property aren't broken down (ADR 0011). */
export const UNCLASSIFIED_LABEL = "Not broken down";

/** Slice colours, in slice order (largest first). */
export const PALETTE = [
  "#0f766e", // brand-700
  "#6366f1", // indigo-500
  "#f59e0b", // amber-500
  "#0ea5e9", // sky-500
  "#fb7185", // rose-400
  "#84cc16", // lime-500
  "#a855f7", // purple-500
  "#14b8a6", // brand-500
  "#f97316", // orange-500
  "#64748b", // slate-500
  "#94a3b8", // slate-400
  "#cbd5e1", // slate-300
];

export function sliceColor(index: number): string {
  return PALETTE[index % PALETTE.length] ?? "#94a3b8";
}

export interface LabelContext {
  people: Person[] | undefined;
  accounts: Account[];
}

export function sliceLabel(group: AllocationGroup, key: string, ctx: LabelContext): string {
  switch (group) {
    case "asset_class":
      return key === "unclassified" ? UNCLASSIFIED_LABEL : (ASSET_CLASS_LABELS[key as AssetClass] ?? key);
    case "wrapper":
      return WRAPPER_LABELS[key as Wrapper] ?? key;
    case "owner":
      if (key === "joint") return "Joint";
      if (ctx.people === undefined) return "…"; // still loading
      return ctx.people.find((p) => p.id === key)?.name ?? "Unknown";
    case "provider":
      if (key === "none") return "No provider";
      return ctx.accounts.find((a) => a.provider?.id === key)?.provider?.name ?? "Unknown";
    case "currency":
      return key;
  }
}

/** "0.641026" -> "64.1%"; null -> "—". */
export function formatShare(share: string | null | undefined, places = 1): string {
  if (share === null || share === undefined || !isDecimal(share)) return "—";
  return `${formatNumber(fractionToPercent(share), places)}%`;
}

/** Slices a donut can draw: positive values only (an overdrawn cash balance is listed, not drawn). */
export function drawable(slices: AllocationSlice[]): AllocationSlice[] {
  return slices.filter((s) => !isNegative(s.value_base) && Number(s.value_base) > 0);
}
