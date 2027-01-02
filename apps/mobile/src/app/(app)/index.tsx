import type { JobRun } from "@fireplan/api-client";
import { router } from "expo-router";
import { useMemo, useState } from "react";
import { Text, View } from "react-native";

import { useAccounts, useJobRuns, usePortfolioSummary, useRefreshNow } from "@/api/portfolio";
import { usePeople } from "@/api/queries";
import {
  Badge,
  Button,
  Card,
  DataTable,
  EmptyRow,
  ErrorState,
  LoadingState,
  Notice,
  Screen,
  Stat,
} from "@/components";
import { accountSubtitle } from "@/features/accounts/describe";
import { AllocationCard } from "@/features/dashboard/AllocationCard";
import { HoldingsCard } from "@/features/dashboard/HoldingsCard";
import { IncomeCard } from "@/features/dashboard/IncomeCard";
import { ReturnsCard } from "@/features/dashboard/ReturnsCard";
import { EMPTY_SELECTION, matches, selectionIds, type Selection } from "@/features/dashboard/selection";
import { SelectionCard } from "@/features/dashboard/SelectionCard";
import { ValueChart } from "@/features/dashboard/ValueChart";
import { useCurrentMe } from "@/features/auth/me-context";
import { formatDate, formatDateTime } from "@/lib/dates";
import { WRAPPER_LABELS, WRAPPER_ORDER } from "@/lib/labels";
import { formatMoney, sumDecimals } from "@/lib/money";

const TASK_LABELS: Record<string, string> = {
  fx: "Exchange rates",
  prices: "Prices",
  revalue: "Valuations",
  refresh: "Refresh",
  daily: "Daily refresh",
  ibkr_sync: "IBKR sync",
};
const STATUS_TONE = { running: "warning", succeeded: "success", failed: "danger" } as const;

export default function DashboardScreen() {
  const me = useCurrentMe();
  const summary = usePortfolioSummary();
  const accounts = useAccounts();
  const people = usePeople();

  return (
    <Screen title="Dashboard" subtitle={me.household.name}>
      {summary.isPending || accounts.isPending ? (
        <Card title="Portfolio">
          <LoadingState />
        </Card>
      ) : summary.isError ? (
        <Card title="Portfolio">
          <ErrorState error={summary.error} onRetry={() => void summary.refetch()} />
        </Card>
      ) : accounts.isError ? (
        <Card title="Portfolio">
          <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} />
        </Card>
      ) : accounts.data.length === 0 ? (
        <Card title="Portfolio">
          <View className="gap-3">
            <EmptyRow message="No accounts yet. Add your accounts, then record or import transactions." />
            <Button title="Add accounts" className="self-start" onPress={() => router.push("/accounts")} />
          </View>
        </Card>
      ) : (
        <PortfolioCards
          summary={summary.data}
          accounts={accounts.data}
          people={people.data}
        />
      )}
      <MarketDataCard />
    </Screen>
  );
}

function PortfolioCards({
  summary,
  accounts,
  people,
}: {
  summary: NonNullable<ReturnType<typeof usePortfolioSummary>["data"]>;
  accounts: NonNullable<ReturnType<typeof useAccounts>["data"]>;
  people: ReturnType<typeof usePeople>["data"];
}) {
  const base = summary.base_currency;
  const values = new Map(summary.accounts.map((a) => [a.account_id, a]));
  const byWrapper = WRAPPER_ORDER.map((wrapper) => {
    const inGroup = accounts.filter((a) => a.wrapper === wrapper);
    return {
      wrapper,
      count: inGroup.length,
      total: sumDecimals(inGroup.map((a) => values.get(a.id)?.value_base)),
    };
  }).filter((g) => g.count > 0);
  const sorted = [...accounts].sort(
    (a, b) =>
      WRAPPER_ORDER.indexOf(a.wrapper) - WRAPPER_ORDER.indexOf(b.wrapper) || a.name.localeCompare(b.name),
  );
  const [selection, setSelection] = useState<Selection>(EMPTY_SELECTION);
  const accountIds = useMemo(() => selectionIds(accounts, selection), [accounts, selection]);

  return (
    <>
      <Card title="Portfolio">
        <View className="gap-4">
          <View className="flex-row flex-wrap gap-10">
            <Stat
              label={`Total (${base})`}
              value={`${summary.estimated ? "≈ " : ""}${formatMoney(summary.total_base, base)}`}
              hint={`As of ${formatDate(summary.as_of)}`}
            />
            {byWrapper.map((g) => (
              <Stat key={g.wrapper} label={WRAPPER_LABELS[g.wrapper]} value={formatMoney(g.total, base, 0)} />
            ))}
          </View>
          {summary.estimated ? (
            <Notice
              tone="warning"
              message="Some values are estimated: a price or exchange rate is missing, so a trade price or book cost was used instead."
            />
          ) : null}
          <Text className="text-sm text-slate-500">
            {summary.valuations_updated_at
              ? `Valuations last updated ${formatDateTime(summary.valuations_updated_at)}.`
              : "Valuations haven't been calculated yet; they update in the background after changes."}
          </Text>
        </View>
      </Card>
      <SelectionCard accounts={accounts} people={people} selection={selection} onChange={setSelection} />
      <ValueChart accountIds={accountIds} />
      <ReturnsCard accountIds={accountIds} />
      <AllocationCard accountIds={accountIds} accounts={accounts} people={people} />
      <IncomeCard accountIds={accountIds} />
      <HoldingsCard accountIds={accountIds} accounts={accounts} />
      <Card title="Accounts">
        <DataTable
          rows={sorted.filter((a) => matches(a, selection))}
          empty="No accounts match the selection."
          rowKey={(a) => a.id}
          minWidth={520}
          columns={[
            {
              key: "name",
              title: "Account",
              render: (a) => (
                <View className="gap-0.5">
                  <Text
                    accessibilityRole="link"
                    className="text-sm font-medium text-brand-700"
                    onPress={() => router.push(`/accounts/${a.id}`)}
                  >
                    {a.name}
                  </Text>
                  <Text className="text-xs text-slate-500" numberOfLines={1}>
                    {accountSubtitle(a, people)}
                  </Text>
                </View>
              ),
            },
            {
              key: "value",
              title: `Value (${base})`,
              width: 150,
              align: "right",
              render: (a) => {
                const v = values.get(a.id);
                if (v?.value_base == null) return "No data yet";
                return `${v.estimated ? "≈ " : ""}${formatMoney(v.value_base, base)}`;
              },
            },
          ]}
        />
      </Card>
    </>
  );
}

function describeRun(run: JobRun): string {
  if (run.status === "failed") return run.error ?? "Failed";
  if (run.status === "running") return "Running…";
  const parts = Object.entries(run.stats).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`);
  return parts.join(", ");
}

function MarketDataCard() {
  const runs = useJobRuns();
  const refresh = useRefreshNow();
  return (
    <Card
      title="Market data"
      description="Prices and exchange rates are fetched every evening; valuations update after each change."
      action={
        <Button
          title="Refresh now"
          size="sm"
          variant="secondary"
          loading={refresh.isPending}
          onPress={() => refresh.mutate()}
        />
      }
    >
      <View className="gap-3">
        {refresh.isSuccess ? (
          <Notice tone="success" message="Refresh queued. The worker picks it up within a few seconds." />
        ) : null}
        {refresh.error ? <Notice tone="error" message={refresh.error.message} /> : null}
        {runs.isPending ? (
          <LoadingState />
        ) : runs.isError ? (
          <ErrorState error={runs.error} onRetry={() => void runs.refetch()} />
        ) : (
          <DataTable<JobRun>
            rows={runs.data}
            rowKey={(r) => r.id}
            minWidth={560}
            empty="No jobs have run yet. Is the worker running?"
            columns={[
              { key: "task", title: "Job", width: 130, render: (r) => TASK_LABELS[r.task] ?? r.task },
              { key: "when", title: "Started", width: 170, render: (r) => formatDateTime(r.started_at) },
              {
                key: "status",
                title: "Status",
                width: 100,
                render: (r) => <Badge label={r.status} tone={STATUS_TONE[r.status]} />,
              },
              { key: "detail", title: "Detail", render: describeRun },
            ]}
          />
        )}
      </View>
    </Card>
  );
}
