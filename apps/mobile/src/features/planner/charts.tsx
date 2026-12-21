/**
 * Planner charts drawn with plain Views (no chart dependency; works on web and native).
 * Money values arrive as decimal strings; they are converted to numbers here for geometry only
 * (bar heights). Every figure shown as text is formatted from the original strings.
 */
import type { FanPoint, IncomeRow } from "@fireplan/api-client";
import { Text, View } from "react-native";

import { formatMoney } from "@/lib/money";
import { formatAgeYears } from "@/lib/planner";

const HEIGHT = 180;

/** Rounds an axis maximum up to 1, 2 or 5 × a power of ten. */
function niceCeil(value: number): number {
  if (value <= 0) return 1;
  const pow = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 5, 10].find((s) => s * pow >= value) ?? 10;
  return step * pow;
}

function axisLabel(value: number): string {
  // Axis ticks are geometry, rounded to whole pounds.
  return formatMoney(String(Math.round(value)), "GBP", 0);
}

function AgeAxis({ ages }: { ages: string[] }) {
  const every = Math.max(1, Math.ceil(ages.length / 8));
  return (
    <View className="mt-1 flex-row">
      {ages.map((age, i) => (
        <View key={i} className="flex-1 items-center">
          {i % every === 0 ? <Text className="text-[10px] text-slate-500">{formatAgeYears(age)}</Text> : null}
        </View>
      ))}
    </View>
  );
}

function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <View className="mt-3 flex-row flex-wrap gap-x-4 gap-y-1">
      {items.map((item) => (
        <View key={item.label} className="flex-row items-center gap-1.5">
          <View style={{ width: 10, height: 10, borderRadius: 2, backgroundColor: item.color }} />
          <Text className="text-xs text-slate-600">{item.label}</Text>
        </View>
      ))}
    </View>
  );
}

/** Liquid wealth by age: the p10–p90 band and the median, with retirement shaded. */
export function FanChart({ points, retirementAge }: { points: FanPoint[]; retirementAge: number | null }) {
  if (points.length === 0) return <Text className="text-sm text-slate-500">No projection.</Text>;
  const p50 = points.map((p) => Number(p.p50));
  const p90 = points.map((p) => Number(p.p90));
  const maxP50 = Math.max(...p50, 1);
  // Optimistic tails can dwarf the median; clip the scale so the middle stays readable.
  const scale = niceCeil(Math.min(Math.max(...p90, 1), maxP50 * 3));
  const clipped = Math.max(...p90) > scale;
  const y = (v: number) => Math.max(0, Math.min(HEIGHT, (v / scale) * HEIGHT));
  return (
    <View accessibilityLabel="Projected liquid wealth by age, 10th to 90th percentile">
      <View className="flex-row">
        <View style={{ height: HEIGHT }} className="w-16 justify-between pr-2">
          <Text className="text-right text-[10px] text-slate-500">{axisLabel(scale)}</Text>
          <Text className="text-right text-[10px] text-slate-500">{axisLabel(scale / 2)}</Text>
          <Text className="text-right text-[10px] text-slate-500">£0</Text>
        </View>
        <View className="flex-1">
          <View style={{ height: HEIGHT }} className="flex-row border-b border-l border-slate-300">
            {points.map((p, i) => {
              const lo = y(Number(p.p10));
              const hi = y(p90[i] ?? 0);
              const retired = retirementAge !== null && Number(p.age_years) >= retirementAge;
              return (
                <View key={p.tax_year} className={retired ? "flex-1 bg-amber-50" : "flex-1"}>
                  <View
                    style={{ position: "absolute", left: 0, right: 0, bottom: lo, height: Math.max(1, hi - lo) }}
                    className="bg-brand-200"
                  />
                  <View
                    style={{ position: "absolute", left: 0, right: 0, bottom: y(p50[i] ?? 0), height: 2 }}
                    className="bg-brand-800"
                  />
                </View>
              );
            })}
          </View>
          <AgeAxis ages={points.map((p) => p.age_years)} />
        </View>
      </View>
      <Legend
        items={[
          { label: "10th–90th percentile", color: "#99f6e4" },
          { label: "Median", color: "#115e59" },
          { label: "Retired", color: "#fffbeb" },
        ]}
      />
      {clipped ? (
        <Text className="mt-1 text-xs text-slate-500">The top of the band is cut off to keep the median readable.</Text>
      ) : null}
    </View>
  );
}

const INCOME_PARTS: { key: keyof IncomeRow; label: string; color: string }[] = [
  { key: "net_stream_income", label: "Income (after tax)", color: "#0f766e" },
  { key: "pension_drawdown", label: "Pension", color: "#6366f1" },
  { key: "isa_drawdown", label: "ISA", color: "#f59e0b" },
  { key: "lisa_drawdown", label: "Lifetime ISA", color: "#fb7185" },
  { key: "gia_drawdown", label: "General account", color: "#0ea5e9" },
  { key: "cash_drawdown", label: "Cash", color: "#94a3b8" },
];

/** Where each retired year's money comes from (deterministic projection, today's money). */
export function IncomeChart({ rows }: { rows: IncomeRow[] }) {
  const retired = rows.filter((r) => Number(r.spending) > 0);
  if (retired.length === 0) return <Text className="text-sm text-slate-500">No retired years in the plan.</Text>;
  const total = (r: IncomeRow) => INCOME_PARTS.reduce((acc, part) => acc + Math.max(0, Number(r[part.key])), 0);
  const scale = niceCeil(Math.max(...retired.map(total), ...retired.map((r) => Number(r.spending)), 1));
  const h = (v: number) => (Math.max(0, v) / scale) * HEIGHT;
  return (
    <View accessibilityLabel="Yearly income sources in retirement">
      <View className="flex-row">
        <View style={{ height: HEIGHT }} className="w-16 justify-between pr-2">
          <Text className="text-right text-[10px] text-slate-500">{axisLabel(scale)}</Text>
          <Text className="text-right text-[10px] text-slate-500">{axisLabel(scale / 2)}</Text>
          <Text className="text-right text-[10px] text-slate-500">£0</Text>
        </View>
        <View className="flex-1">
          <View style={{ height: HEIGHT }} className="flex-row items-end gap-px border-b border-l border-slate-300">
            {retired.map((r) => (
              <View key={r.tax_year} className="flex-1" style={{ height: HEIGHT, justifyContent: "flex-end" }}>
                {INCOME_PARTS.map((part) => {
                  const value = Number(r[part.key]);
                  return value > 0 ? (
                    <View key={part.key} style={{ height: h(value), backgroundColor: part.color }} />
                  ) : null;
                })}
                <View
                  style={{ position: "absolute", left: 0, right: 0, bottom: h(Number(r.spending)), height: 2 }}
                  className="bg-slate-900"
                />
              </View>
            ))}
          </View>
          <AgeAxis ages={retired.map((r) => r.age_years)} />
        </View>
      </View>
      <Legend
        items={[
          ...INCOME_PARTS.map(({ label, color }) => ({ label, color })),
          { label: "Spending", color: "#0f172a" },
        ]}
      />
      <Text className="mt-1 text-xs text-slate-500">
        Pension withdrawals are shown before tax, so bars can sit above the spending line.
      </Text>
    </View>
  );
}
