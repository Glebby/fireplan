import type { PeriodReturn } from "@fireplan/api-client";
import { Text, View } from "react-native";

import { usePortfolioReturns } from "@/api/portfolio";
import { Card, DataTable, EmptyRow, ErrorState, LoadingState, Notice } from "@/components";
import { formatDate } from "@/lib/dates";
import { formatMoney } from "@/lib/money";

import { formatRate, PERIOD_LABELS } from "./series";

/** Time- and money-weighted returns over the standard periods (ADR 0010). */
export function ReturnsCard({ accountIds }: { accountIds: string[] | undefined }) {
  const returns = usePortfolioReturns(accountIds);
  const noMatch = accountIds !== undefined && accountIds.length === 0;
  const currency = returns.data?.base_currency ?? "GBP";
  const periods = returns.data?.periods ?? [];

  return (
    <Card
      title="Returns"
      description="Time-weighted return (TWR) measures the investments, whatever the timing of money in and out. Money-weighted return (XIRR) is your own return, including that timing. Periods over a year are shown per year."
    >
      {noMatch ? (
        <EmptyRow message="No accounts match the selection." />
      ) : returns.isPending ? (
        <LoadingState />
      ) : returns.isError ? (
        <ErrorState error={returns.error} onRetry={() => void returns.refetch()} />
      ) : periods.length === 0 ? (
        <EmptyRow message="No valuations yet, so no returns." />
      ) : (
        <View className={returns.isPlaceholderData ? "gap-3 opacity-50" : "gap-3"}>
          {returns.isPlaceholderData ? <Text className="text-sm text-slate-500">Updating…</Text> : null}
          <DataTable<PeriodReturn>
            rows={periods}
            rowKey={(p) => p.period}
            minWidth={640}
            columns={[
              {
                key: "period",
                title: "Period",
                render: (p) => (
                  <View className="gap-0.5">
                    <Text className="text-sm font-medium text-slate-900">{PERIOD_LABELS[p.period]}</Text>
                    <Text className="text-xs text-slate-500">From {formatDate(p.start)}</Text>
                  </View>
                ),
              },
              {
                key: "twr",
                title: "TWR",
                width: 100,
                align: "right",
                render: (p) => `${formatRate(p.twr)}${p.annualised && p.twr !== null ? " a year" : ""}`,
              },
              {
                key: "mwr",
                title: "XIRR",
                width: 100,
                align: "right",
                render: (p) => `${formatRate(p.mwr)}${p.annualised && p.mwr !== null ? " a year" : ""}`,
              },
              {
                key: "flows",
                title: "Net money in",
                width: 130,
                align: "right",
                render: (p) => formatMoney(p.net_flows, currency, 0),
              },
              {
                key: "gain",
                title: "Gain",
                width: 130,
                align: "right",
                render: (p) => `${p.estimated ? "≈ " : ""}${formatMoney(p.gain, currency, 0)}`,
              },
            ]}
          />
          {periods.some((p) => p.estimated) ? (
            <Notice
              tone="warning"
              message="≈ Some daily values were estimated (a price or exchange rate was missing), so these returns are approximate."
            />
          ) : null}
        </View>
      )}
    </Card>
  );
}
