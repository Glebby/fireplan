import { useState } from "react";
import { Text, View, type LayoutChangeEvent } from "react-native";
import { LineChart } from "react-native-gifted-charts";

import { Card, EmptyRow, ErrorState, LoadingState, SegmentedControl, Stat } from "@/components";
import { usePortfolioSeries } from "@/api/portfolio";
import { formatDate, todayIso } from "@/lib/dates";
import { CURRENCY_SYMBOLS, formatMoney, subtractDecimal } from "@/lib/money";

import { axisBounds, axisSections, compactAmount, RANGE_OPTIONS, rangeStart, toChartPoints, type ChartPoint, type ChartRange } from "./series";

const VALUE_COLOR = "#0f766e"; // brand-700
const CONTRIBUTIONS_COLOR = "#6366f1"; // indigo-500
const HEIGHT = 220;
const Y_LABEL_WIDTH = 56;
const LABELS = 5;

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function shortMonth(day: string): string {
  const [y, m] = day.split("-");
  return `${MONTHS[Number(m) - 1] ?? ""} ${y?.slice(2) ?? ""}`;
}

function Legend() {
  return (
    <View className="flex-row flex-wrap gap-4">
      {[
        { label: "Value", color: VALUE_COLOR },
        { label: "Net contributions", color: CONTRIBUTIONS_COLOR },
      ].map((item) => (
        <View key={item.label} className="flex-row items-center gap-1.5">
          <View className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: item.color }} />
          <Text className="text-xs text-slate-600">{item.label}</Text>
        </View>
      ))}
    </View>
  );
}

function Tooltip({ point, currency }: { point: ChartPoint; currency: string }) {
  return (
    <View className="gap-0.5 rounded-md border border-slate-200 bg-white px-2 py-1.5 shadow-sm">
      <Text className="text-xs font-medium text-slate-900">{formatDate(point.day)}</Text>
      <Text className="text-xs text-slate-700">Value {formatMoney(point.raw.value, currency, 0)}</Text>
      <Text className="text-xs text-slate-700">
        Contributions {formatMoney(point.raw.net_contributions, currency, 0)}
      </Text>
    </View>
  );
}

/** Value against net contributions over time: growth is the gap between the two lines. */
export function ValueChart({ accountIds }: { accountIds: string[] | undefined }) {
  const [range, setRange] = useState<ChartRange>("1y");
  const [width, setWidth] = useState(0);
  const series = usePortfolioSeries(accountIds, rangeStart(range, todayIso()));
  const onLayout = (e: LayoutChangeEvent) => setWidth(Math.round(e.nativeEvent.layout.width));

  const noMatch = accountIds !== undefined && accountIds.length === 0;
  const points = series.data ? toChartPoints(series.data.points) : [];
  const currency = series.data?.base_currency ?? "GBP";
  const symbol = CURRENCY_SYMBOLS[currency] ?? "";
  const last = series.data?.points.at(-1);
  const first = series.data?.points[0];
  const plotWidth = Math.max(0, width - Y_LABEL_WIDTH - 16);
  const spacing = points.length > 1 ? plotWidth / (points.length - 1) : plotWidth;
  const axis = axisBounds(points.flatMap((p) => [p.value, p.contributions]));
  // gifted-charts shifts a positive baseline with yAxisOffset; a negative one via mostNegativeValue.
  const shifted = axis.offset > 0;
  const sections = axisSections(axis);
  // Date labels under the plot, drawn here: the library squeezes per-point labels into `spacing`.
  const xLabels =
    points.length > 1
      ? Array.from({ length: LABELS }, (_, i) => points[Math.round((i * (points.length - 1)) / (LABELS - 1))])
      : points;

  return (
    <Card
      title="Value over time"
      description="Value against net contributions (money in less money out). The gap between them is growth."
      action={
        <SegmentedControl
          label="Chart range"
          options={RANGE_OPTIONS}
          value={range}
          onChange={setRange}
        />
      }
    >
      {noMatch ? (
        <EmptyRow message="No accounts match the selection." />
      ) : series.isPending ? (
        <LoadingState />
      ) : series.isError ? (
        <ErrorState error={series.error} onRetry={() => void series.refetch()} />
      ) : points.length === 0 ? (
        <EmptyRow message="No valuations yet. They're calculated in the background after transactions or valuations are added." />
      ) : (
        <View className={series.isPlaceholderData ? "gap-4 opacity-50" : "gap-4"}>
          {series.isPlaceholderData ? <Text className="text-sm text-slate-500">Updating…</Text> : null}
          {last ? (
            <View className="flex-row flex-wrap gap-10">
              <Stat label="Value" value={formatMoney(last.value, currency, 0)} hint={`On ${formatDate(last.day)}`} />
              <Stat label="Net contributions" value={formatMoney(last.net_contributions, currency, 0)} />
              <Stat
                label="Growth"
                value={formatMoney(subtractDecimal(last.value, last.net_contributions), currency, 0)}
                hint="Value less net contributions, all time"
              />
            </View>
          ) : null}
          <View onLayout={onLayout} accessibilityLabel="Value over time chart" className="overflow-hidden">
            {width > 0 ? (
              <LineChart
                data={points.map((p) => ({ value: p.value }))}
                data2={points.map((p) => ({ value: p.contributions }))}
                height={HEIGHT}
                width={plotWidth}
                spacing={spacing}
                initialSpacing={0}
                endSpacing={0}
                yAxisOffset={shifted ? axis.offset : undefined}
                maxValue={shifted ? axis.span : axis.offset + axis.span}
                stepValue={sections.step}
                noOfSections={sections.above}
                noOfSectionsBelowXAxis={sections.below || undefined}
                mostNegativeValue={sections.below ? axis.offset : undefined}
                xAxisLabelsHeight={0}
                yAxisLabelWidth={Y_LABEL_WIDTH}
                formatYLabel={(label) => compactAmount(Number(label), symbol)}
                yAxisTextStyle={{ fontSize: 11, color: "#64748b" }}
                rulesColor="#e2e8f0"
                xAxisColor="#cbd5e1"
                yAxisColor="transparent"
                color1={VALUE_COLOR}
                color2={CONTRIBUTIONS_COLOR}
                thickness1={2}
                thickness2={2}
                areaChart
                startFillColor1={VALUE_COLOR}
                endFillColor1={VALUE_COLOR}
                startOpacity={0.15}
                endOpacity={0.02}
                startFillColor2="transparent"
                endFillColor2="transparent"
                hideDataPoints
                disableScroll
                adjustToWidth
                pointerConfig={{
                  pointerStripColor: "#94a3b8",
                  pointerStripWidth: 1,
                  pointerColor: VALUE_COLOR,
                  radius: 4,
                  pointerLabelWidth: 170,
                  pointerLabelHeight: 64,
                  autoAdjustPointerLabelPosition: true,
                  activatePointersOnLongPress: false,
                  pointerLabelComponent: (items: unknown, _secondary: unknown, index: number) => {
                    const point = points[index];
                    return point ? <Tooltip point={point} currency={currency} /> : null;
                  },
                }}
              />
            ) : null}
            {width > 0 ? (
              <View className="flex-row justify-between" style={{ marginLeft: Y_LABEL_WIDTH, width: plotWidth }}>
                {xLabels.map((p, i) =>
                  p ? (
                    <Text key={`${p.day}-${i}`} className="text-xs text-slate-500">
                      {shortMonth(p.day)}
                    </Text>
                  ) : null,
                )}
              </View>
            ) : null}
          </View>
          <View className="flex-row flex-wrap items-center justify-between gap-2">
            <Legend />
            {first && last ? (
              <Text className="text-xs text-slate-500">
                {formatDate(first.day)} to {formatDate(last.day)}
              </Text>
            ) : null}
          </View>
        </View>
      )}
    </Card>
  );
}
