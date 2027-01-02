import type { Account, AllocationSlice, Person } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";
import { PieChart } from "react-native-gifted-charts";

import { usePortfolioAllocation } from "@/api/portfolio";
import { Card, Checkbox, EmptyRow, ErrorState, LoadingState, Notice, SegmentedControl } from "@/components";
import { formatMoney, isNegative } from "@/lib/money";

import {
  GROUP_OPTIONS,
  drawable,
  formatShare,
  sliceColor,
  sliceLabel,
  type AllocationGroup,
} from "./allocation";

const RADIUS = 90;

function SliceRow({
  label,
  slice,
  color,
  currency,
}: {
  label: string;
  slice: AllocationSlice;
  color: string;
  currency: string;
}) {
  const share = slice.share ?? "0";
  // Bar width is presentation only (a float is fine here, ADR 0010).
  const width = Math.max(0, Math.min(100, Number(share) * 100));
  return (
    <View accessibilityLabel={`${label}: ${formatShare(slice.share)}`} className="gap-1">
      <View className="flex-row items-center justify-between gap-3">
        <View className="flex-1 flex-row items-center gap-2">
          <View className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: color }} />
          <Text className="flex-1 text-sm text-slate-800" numberOfLines={1}>
            {label}
          </Text>
        </View>
        <Text className="w-28 text-right text-sm text-slate-700">{formatMoney(slice.value_base, currency, 0)}</Text>
        <Text className="w-14 text-right text-sm font-medium text-slate-900">{formatShare(slice.share)}</Text>
      </View>
      <View className="h-1.5 rounded-full bg-slate-100">
        <View
          className="h-1.5 rounded-full"
          style={{ width: `${isNegative(slice.value_base) ? 0 : width}%`, backgroundColor: color }}
        />
      </View>
    </View>
  );
}

/** Today's value split by asset class, wrapper, owner, provider or currency (ADR 0011). */
export function AllocationCard({
  accountIds,
  accounts,
  people,
}: {
  accountIds: string[] | undefined;
  accounts: Account[];
  people: Person[] | undefined;
}) {
  const [group, setGroup] = useState<AllocationGroup>("asset_class");
  const [includeProperty, setIncludeProperty] = useState(false);
  const allocation = usePortfolioAllocation(accountIds, includeProperty);
  const noMatch = accountIds !== undefined && accountIds.length === 0;
  const selected = accountIds === undefined ? accounts : accounts.filter((a) => accountIds.includes(a.id));
  const data = allocation.data;
  const currency = data?.base_currency ?? "GBP";
  const slices = data?.[group] ?? [];
  const colored = slices.map((s, i) => ({ slice: s, color: sliceColor(i), label: sliceLabel(group, s.key, { people, accounts }) }));
  const pie = drawable(slices).map((s) => {
    const c = colored.find((x) => x.slice.key === s.key);
    return { value: Number(s.value_base), color: c?.color ?? "#94a3b8" };
  });

  return (
    <Card
      title="Allocation"
      description="Today's value of the selection, split different ways."
      action={
        <SegmentedControl label="Split by" options={GROUP_OPTIONS} value={group} onChange={setGroup} />
      }
    >
      <View className="gap-4">
        <Checkbox
          label="Include property"
          hint="The home is left out by default, so the split shows your investments."
          checked={includeProperty}
          onChange={setIncludeProperty}
        />
        {noMatch ? (
          <EmptyRow message="No accounts match the selection." />
        ) : allocation.isPending ? (
          <LoadingState />
        ) : allocation.isError ? (
          <ErrorState error={allocation.error} onRetry={() => void allocation.refetch()} />
        ) : !data || slices.length === 0 ? (
          <EmptyRow
            message={
              !includeProperty && selected.every((a) => a.wrapper === "property") && selected.length > 0
                ? "Only property in the selection. Tick \"Include property\" to see it."
                : "Nothing to split yet: add transactions or valuations."
            }
          />
        ) : (
          <View className={allocation.isPlaceholderData ? "gap-4 opacity-50" : "gap-4"}>
            {allocation.isPlaceholderData ? <Text className="text-sm text-slate-500">Updating…</Text> : null}
            <View className="flex-row flex-wrap items-center gap-8">
              {pie.length > 0 ? (
                <View accessibilityLabel="Allocation chart">
                  <PieChart
                    data={pie}
                    donut
                    radius={RADIUS}
                    innerRadius={RADIUS * 0.62}
                    centerLabelComponent={() => (
                      <View className="items-center">
                        <Text className="text-xs text-slate-500">Total</Text>
                        <Text className="text-sm font-semibold text-slate-900">
                          {formatMoney(data.total_base, currency, 0)}
                        </Text>
                      </View>
                    )}
                  />
                </View>
              ) : null}
              <View className="min-w-64 flex-1 gap-3">
                {colored.map((c) => (
                  <SliceRow key={c.slice.key} label={c.label} slice={c.slice} color={c.color} currency={currency} />
                ))}
              </View>
            </View>
            {data.estimated ? (
              <Notice
                tone="warning"
                message="Some values are estimated: a price or exchange rate is missing, so a trade price or book cost was used instead."
              />
            ) : null}
            {group === "asset_class" && data.guessed_base !== "0" ? (
              <Notice
                tone="info"
                message={`${formatMoney(data.guessed_base, currency, 0)} is in funds whose asset-class split was guessed from the name. Check them on the Instruments page.`}
              />
            ) : null}
            {!includeProperty && data.property_excluded_base !== "0" ? (
              <Text className="text-sm text-slate-500">
                Leaves out {formatMoney(data.property_excluded_base, currency, 0)} of property.
              </Text>
            ) : null}
          </View>
        )}
      </View>
    </Card>
  );
}
