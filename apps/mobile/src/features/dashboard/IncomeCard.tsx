import { useState } from "react";
import { Pressable, Text, View, type LayoutChangeEvent } from "react-native";
import { BarChart } from "react-native-gifted-charts";

import { usePortfolioIncome } from "@/api/portfolio";
import { Card, EmptyRow, ErrorState, LoadingState, Notice, Stat } from "@/components";
import { CURRENCY_SYMBOLS, formatMoney } from "@/lib/money";

import { DIVIDEND_COLOR, INTEREST_COLOR, incomeBars, isEmptyIncome, labelEvery, monthLabel } from "./income";
import { axisBounds, axisSections, compactAmount } from "./series";

const HEIGHT = 180;
const Y_LABEL_WIDTH = 56;

function Legend() {
  return (
    <View className="flex-row flex-wrap gap-4">
      {[
        { label: "Dividends", color: DIVIDEND_COLOR },
        { label: "Interest", color: INTEREST_COLOR },
      ].map((item) => (
        <View key={item.label} className="flex-row items-center gap-1.5">
          <View className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: item.color }} />
          <Text className="text-xs text-slate-600">{item.label}</Text>
        </View>
      ))}
    </View>
  );
}

/** Dividends and interest by month: the last 12 full months and this month so far (#42). */
export function IncomeCard({ accountIds }: { accountIds: string[] | undefined }) {
  const income = usePortfolioIncome(accountIds);
  const [width, setWidth] = useState(0);
  const [picked, setPicked] = useState<string | null>(null);
  const onLayout = (e: LayoutChangeEvent) => setWidth(Math.round(e.nativeEvent.layout.width));
  const noMatch = accountIds !== undefined && accountIds.length === 0;
  const data = income.data;
  const currency = data?.base_currency ?? "GBP";
  const symbol = CURRENCY_SYMBOLS[currency] ?? "";
  const months = data?.months ?? [];
  const bars = incomeBars(months);
  // At least 4 tall, so each of the 4 steps is a whole unit and the labels don't repeat.
  const axis = axisBounds([0, 4, ...bars.map((b) => b.dividends + b.interest)]);
  const sections = axisSections(axis);
  const plotWidth = Math.max(0, width - Y_LABEL_WIDTH - 16);
  const slot = bars.length ? plotWidth / bars.length : 0;
  const barWidth = Math.max(4, slot * 0.6);
  // On narrow screens, label every nth bar, counted back from the current month.
  const every = labelEvery(slot);
  const selected = months.find((m) => m.month === picked) ?? months.at(-2) ?? months.at(-1);

  return (
    <Card
      title="Income"
      description="Dividends and interest paid into the selected accounts, by month. The last bar is this month so far."
    >
      {noMatch ? (
        <EmptyRow message="No accounts match the selection." />
      ) : income.isPending ? (
        <LoadingState />
      ) : income.isError ? (
        <ErrorState error={income.error} onRetry={() => void income.refetch()} />
      ) : !data ? null : (
        <View className={income.isPlaceholderData ? "gap-4 opacity-50" : "gap-4"}>
          {income.isPlaceholderData ? <Text className="text-sm text-slate-500">Updating…</Text> : null}
          <View className="flex-row flex-wrap gap-10">
            <Stat label="Last 12 months" value={formatMoney(data.trailing_12m_total, currency, 0)} hint="Full months" />
            <Stat label="Dividends" value={formatMoney(data.trailing_12m_dividends, currency, 0)} />
            <Stat label="Interest" value={formatMoney(data.trailing_12m_interest, currency, 0)} />
          </View>
          {isEmptyIncome(months) ? (
            <EmptyRow message="No dividends or interest in the last 12 months." />
          ) : (
            <>
              <View onLayout={onLayout} accessibilityLabel="Income by month chart" className="overflow-hidden">
                {width > 0 ? (
                  <BarChart
                    stackData={bars.map((b) => ({
                      stacks: [
                        { value: b.dividends, color: DIVIDEND_COLOR },
                        { value: b.interest, color: INTEREST_COLOR, marginBottom: 0 },
                      ],
                      onPress: () => setPicked(b.month),
                    }))}
                    height={HEIGHT}
                    width={plotWidth}
                    barWidth={barWidth}
                    spacing={slot - barWidth}
                    initialSpacing={(slot - barWidth) / 2}
                    endSpacing={0}
                    maxValue={axis.span}
                    stepValue={sections.step}
                    noOfSections={sections.above}
                    yAxisLabelWidth={Y_LABEL_WIDTH}
                    formatYLabel={(label) => compactAmount(Number(label), symbol)}
                    yAxisTextStyle={{ fontSize: 11, color: "#64748b" }}
                    xAxisLabelsHeight={0}
                    rulesColor="#e2e8f0"
                    xAxisColor="#cbd5e1"
                    yAxisColor="transparent"
                    barBorderRadius={2}
                    disableScroll
                    isAnimated={false}
                  />
                ) : null}
                {/* Our own x labels: the chart clips each label to its bar's width. On narrow
                    screens only every nth month is labelled, counted back from this month. */}
                {width > 0 ? (
                  <View style={{ height: 16, marginLeft: Y_LABEL_WIDTH, width: plotWidth }}>
                    {bars.map((b, i) =>
                      (bars.length - 1 - i) % every === 0 ? (
                        <Text
                          key={b.month}
                          numberOfLines={1}
                          className="absolute text-center text-slate-500"
                          style={{ fontSize: 10, left: i * slot + slot / 2 - 20, width: 40 }}
                        >
                          {b.label}
                        </Text>
                      ) : null,
                    )}
                  </View>
                ) : null}
              </View>
              <Legend />
            </>
          )}
          {/* Month details: pick a month (the chart's bars also select one). */}
          <View className="gap-2">
            <View accessibilityRole="toolbar" aria-label="Month" className="flex-row flex-wrap gap-1.5">
              {months.map((m) => {
                const on = m.month === selected?.month;
                return (
                  <Pressable
                    key={m.month}
                    role="button"
                    aria-pressed={on}
                    aria-label={monthLabel(m.month, true)}
                    onPress={() => setPicked(m.month)}
                    className={on ? "rounded bg-slate-800 px-2 py-0.5" : "rounded bg-slate-100 px-2 py-0.5 web:hover:bg-slate-200"}
                  >
                    <Text className={on ? "text-xs text-white" : "text-xs text-slate-600"}>{monthLabel(m.month)}</Text>
                  </Pressable>
                );
              })}
            </View>
            {selected ? (
              <Text className="text-sm text-slate-700">
                {monthLabel(selected.month, true)}: dividends {formatMoney(selected.dividends, currency)}, interest{" "}
                {formatMoney(selected.interest, currency)}, total {formatMoney(selected.total, currency)}.
              </Text>
            ) : null}
          </View>
          {data.unconverted > 0 ? (
            <Notice
              tone="warning"
              message={`${data.unconverted} payment${data.unconverted === 1 ? " is" : "s are"} left out: there's no exchange rate for ${data.unconverted === 1 ? "its currency on or before its date" : "their currencies on or before their dates"}.`}
            />
          ) : null}
        </View>
      )}
    </Card>
  );
}
