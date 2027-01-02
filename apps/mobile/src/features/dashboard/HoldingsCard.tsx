import type { Account, MergedHoldings } from "@fireplan/api-client";
import { router } from "expo-router";
import { Text, View } from "react-native";

import { useMergedHoldings } from "@/api/portfolio";
import { Badge, Card, DataTable, EmptyRow, ErrorState, LoadingState } from "@/components";
import { formatDate } from "@/lib/dates";
import { ASSET_CLASS_LABELS } from "@/lib/labels";
import { formatMoney, formatPrice, formatQuantity, isNegative } from "@/lib/money";

import { UNCLASSIFIED_LABEL } from "./allocation";

/** One table row: an instrument across accounts, cash in one currency, or a manual account. */
export type HoldingRow =
  | { kind: "instrument"; key: string; holding: MergedHoldings["holdings"][number] }
  | { kind: "cash"; key: string; cash: MergedHoldings["cash"][number] }
  | { kind: "manual"; key: string; manual: MergedHoldings["manual"][number] };

export function holdingRows(data: MergedHoldings): HoldingRow[] {
  return [
    ...data.holdings.map((holding) => ({ kind: "instrument" as const, key: `i-${holding.instrument_id}`, holding })),
    ...data.cash.map((cash) => ({ kind: "cash" as const, key: `c-${cash.currency}`, cash })),
    ...data.manual.map((manual) => ({ kind: "manual" as const, key: `m-${manual.account_id}`, manual })),
  ];
}

function accountNames(ids: string[], accounts: Account[]): string {
  const names = ids.map((id) => accounts.find((a) => a.id === id)?.name ?? "Unknown account");
  return [...new Set(names)].join(", ");
}

/** Holdings merged across the selected accounts (ADR 0011). */
export function HoldingsCard({ accountIds, accounts }: { accountIds: string[] | undefined; accounts: Account[] }) {
  const merged = useMergedHoldings(accountIds);
  const noMatch = accountIds !== undefined && accountIds.length === 0;
  const data = merged.data;
  const currency = data?.base_currency ?? "GBP";
  const rows = data ? holdingRows(data) : [];

  return (
    <Card
      title="Holdings"
      description={
        data
          ? `Across the selected accounts, as of ${formatDate(data.as_of)}. Total ${data.estimated ? "≈ " : ""}${formatMoney(data.total_base, currency)}.`
          : "Across the selected accounts."
      }
    >
      {noMatch ? (
        <EmptyRow message="No accounts match the selection." />
      ) : merged.isPending ? (
        <LoadingState />
      ) : merged.isError ? (
        <ErrorState error={merged.error} onRetry={() => void merged.refetch()} />
      ) : (
        <View className={merged.isPlaceholderData ? "gap-2 opacity-50" : "gap-2"}>
          {merged.isPlaceholderData ? <Text className="text-sm text-slate-500">Updating…</Text> : null}
          <DataTable<HoldingRow>
            rows={rows}
            rowKey={(r) => r.key}
            minWidth={720}
            empty="No holdings yet."
            columns={[
              {
                key: "name",
                title: "Holding",
                render: (r) => {
                  if (r.kind === "instrument") {
                    const h = r.holding;
                    return (
                      <View className="gap-0.5">
                        <Text className="text-sm font-medium text-slate-900" numberOfLines={3}>
                          {h.name}
                        </Text>
                        {h.allocation_guessed ? (
                          <View className="flex-row">
                            <Badge label="Asset class guessed" tone="warning" />
                          </View>
                        ) : null}
                        <Text className="text-xs text-slate-500" numberOfLines={1}>
                          {[h.isin, accountNames(h.accounts.map((a) => a.account_id), accounts)]
                            .filter(Boolean)
                            .join(" · ")}
                        </Text>
                      </View>
                    );
                  }
                  if (r.kind === "cash") {
                    return (
                      <View className="gap-0.5">
                        <Text className="text-sm font-medium text-slate-900">Cash ({r.cash.currency})</Text>
                        <Text className="text-xs text-slate-500" numberOfLines={1}>
                          {accountNames(r.cash.account_ids, accounts)}
                        </Text>
                      </View>
                    );
                  }
                  const account = accounts.find((a) => a.id === r.manual.account_id);
                  const cls =
                    r.manual.asset_class === "unclassified"
                      ? UNCLASSIFIED_LABEL
                      : (ASSET_CLASS_LABELS[r.manual.asset_class as keyof typeof ASSET_CLASS_LABELS] ??
                        r.manual.asset_class);
                  return (
                    <View className="gap-0.5">
                      <Text
                        accessibilityRole="link"
                        className="text-sm font-medium text-brand-700"
                        onPress={() => router.push(`/accounts/${r.manual.account_id}`)}
                      >
                        {account?.name ?? "Unknown account"}
                      </Text>
                      <Text className="text-xs text-slate-500">
                        {cls} · valued {formatDate(r.manual.valuation_date)}
                      </Text>
                    </View>
                  );
                },
              },
              {
                key: "quantity",
                title: "Quantity",
                width: 100,
                align: "right",
                render: (r) =>
                  r.kind === "instrument"
                    ? formatQuantity(r.holding.quantity)
                    : r.kind === "cash"
                      ? formatMoney(r.cash.amount, r.cash.currency)
                      : "",
              },
              {
                key: "price",
                title: "Price",
                width: 110,
                align: "right",
                render: (r) =>
                  r.kind === "instrument" && r.holding.price !== null
                    ? formatPrice(r.holding.price, r.holding.currency)
                    : "",
              },
              {
                key: "value",
                title: `Value (${currency})`,
                width: 120,
                align: "right",
                render: (r) => {
                  if (r.kind === "instrument") {
                    return `${r.holding.estimated ? "≈ " : ""}${formatMoney(r.holding.value_base, currency)}`;
                  }
                  const value = r.kind === "cash" ? r.cash.amount_base : r.manual.value_base;
                  return value === null ? "No exchange rate" : formatMoney(value, currency);
                },
              },
              {
                key: "cost",
                title: "Book cost",
                width: 110,
                align: "right",
                render: (r) => {
                  if (r.kind !== "instrument") return "";
                  // null: a buy's cost couldn't be converted (no exchange rate).
                  return r.holding.book_cost_base === null ? "—" : formatMoney(r.holding.book_cost_base, currency);
                },
              },
              {
                key: "gain",
                title: "Gain",
                width: 110,
                align: "right",
                render: (r) => {
                  if (r.kind !== "instrument") return "";
                  const gain = r.holding.gain_base;
                  // Valued at book cost (no price or exchange rate): there's no gain to show.
                  if (gain === null) return "—";
                  return (
                    <Text
                      className={
                        isNegative(gain) ? "text-right text-sm text-red-700" : "text-right text-sm text-slate-800"
                      }
                    >
                      {formatMoney(gain, currency)}
                    </Text>
                  );
                },
              },
            ]}
          />
        </View>
      )}
    </Card>
  );
}
