import { router } from "expo-router";
import { useState } from "react";
import { View } from "react-native";

import { useAccounts, usePortfolioSummary } from "@/api/portfolio";
import { usePeople } from "@/api/queries";
import {
  Badge,
  Button,
  Card,
  EmptyRow,
  ErrorState,
  ListRow,
  LoadingState,
  Screen,
} from "@/components";
import { AccountForm } from "@/features/accounts/AccountForm";
import { accountSubtitle } from "@/features/accounts/describe";
import { WRAPPER_ORDER } from "@/lib/labels";
import { formatMoney } from "@/lib/money";

export default function AccountsScreen() {
  const accounts = useAccounts();
  const people = usePeople();
  const summary = usePortfolioSummary();
  const [adding, setAdding] = useState(false);

  const values = new Map(summary.data?.accounts.map((a) => [a.account_id, a]) ?? []);
  const base = summary.data?.base_currency ?? "GBP";
  const list = [...(accounts.data ?? [])].sort(
    (a, b) =>
      WRAPPER_ORDER.indexOf(a.wrapper) - WRAPPER_ORDER.indexOf(b.wrapper) || a.name.localeCompare(b.name),
  );

  return (
    <Screen title="Accounts" subtitle="Investment accounts, pensions, cash and property.">
      <Card
        title="Your accounts"
        action={
          !adding && accounts.isSuccess ? (
            <Button title="Add account" size="sm" onPress={() => setAdding(true)} />
          ) : null
        }
      >
        {adding ? (
          <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
            <AccountForm
              onDone={(created) => {
                setAdding(false);
                if (created) router.push(`/accounts/${created.id}`);
              }}
            />
          </View>
        ) : null}
        {accounts.isPending ? (
          <LoadingState />
        ) : accounts.isError ? (
          <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} />
        ) : list.length === 0 ? (
          adding ? null : (
            <EmptyRow message="No accounts yet. Add your ISAs, pensions, savings and other accounts." />
          )
        ) : (
          <View>
            {list.map((account, index) => {
              const value = values.get(account.id);
              return (
                <ListRow
                  key={account.id}
                  last={index === list.length - 1}
                  title={account.name}
                  subtitle={accountSubtitle(account, people.data)}
                  badges={
                    <>
                      {account.kind === "manual" ? <Badge label="Manual" /> : null}
                      {!account.include_in_planner ? <Badge label="Not in planner" tone="warning" /> : null}
                      {account.tags.map((t) => (
                        <Badge key={t.id} label={t.name} tone="brand" />
                      ))}
                    </>
                  }
                  actions={
                    <>
                      {summary.isSuccess ? (
                        <Badge
                          label={
                            value?.value_base != null
                              ? `${value.estimated ? "≈ " : ""}${formatMoney(value.value_base, base)}`
                              : "No data yet"
                          }
                          tone={value?.value_base != null ? "neutral" : "warning"}
                        />
                      ) : null}
                      <Button
                        title="Open"
                        variant="secondary"
                        size="sm"
                        accessibilityLabel={`Open ${account.name}`}
                        onPress={() => router.push(`/accounts/${account.id}`)}
                      />
                    </>
                  }
                />
              );
            })}
          </View>
        )}
      </Card>
    </Screen>
  );
}
