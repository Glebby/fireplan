import { router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { View } from "react-native";

import { isApiError } from "@/api/errors";
import { useAccounts, useDeleteAccount, usePortfolioSummary, useTransactions, useValuations } from "@/api/portfolio";
import { usePeople } from "@/api/queries";
import { Badge, Button, Card, ConfirmDialog, ErrorState, LoadingState, Notice, Screen, Stat } from "@/components";
import { HoldingsCard, TransactionsCard, ValuationsCard } from "@/features/accounts/AccountPanels";
import { AccountForm } from "@/features/accounts/AccountForm";
import { accountSubtitle } from "@/features/accounts/describe";
import { formatMoney } from "@/lib/money";

export default function AccountScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const accounts = useAccounts();
  const people = usePeople();
  const summary = usePortfolioSummary();
  const remove = useDeleteAccount();
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // Used to decide whether the account's tracking kind may still change.
  const txs = useTransactions(id, 0);
  const vals = useValuations(id);

  const account = accounts.data?.find((a) => a.id === id);
  if (accounts.isPending) {
    return <Screen title="Account"><LoadingState /></Screen>;
  }
  if (accounts.isError) {
    return (
      <Screen title="Account">
        <ErrorState error={accounts.error} onRetry={() => void accounts.refetch()} />
      </Screen>
    );
  }
  if (!account) {
    return (
      <Screen title="Account not found">
        <Notice message="This account doesn't exist or was deleted." />
        <Button title="Back to accounts" variant="secondary" onPress={() => router.replace("/accounts")} className="self-start" />
      </Screen>
    );
  }

  const value = summary.data?.accounts.find((a) => a.account_id === account.id);
  const base = summary.data?.base_currency ?? "GBP";
  const hasData = (txs.data?.total ?? 0) > 0 || (vals.data?.length ?? 0) > 0;

  return (
    <Screen title={account.name} subtitle={accountSubtitle(account, people.data)}>
      <Card
        action={
          editing ? null : (
            <View className="flex-row gap-2">
              <Button title="Edit" size="sm" variant="secondary" onPress={() => setEditing(true)} />
              <Button
                title="Delete"
                size="sm"
                variant="secondary"
                onPress={() => {
                  remove.reset();
                  setDeleting(true);
                }}
              />
            </View>
          )
        }
        title="Overview"
      >
        {editing ? (
          <AccountForm account={account} kindLocked={hasData} onDone={() => setEditing(false)} />
        ) : (
          <View className="gap-3">
            <Stat
              label={`Current value (${base})`}
              value={value?.value_base != null ? formatMoney(value.value_base, base) : "No data yet"}
              hint={value?.estimated ? "Estimated: some prices or exchange rates are missing." : undefined}
            />
            <View className="flex-row flex-wrap gap-2">
              <Badge label={account.kind === "ledger" ? "Tracks transactions" : "Manual valuations"} />
              {!account.include_in_planner ? <Badge label="Not in planner" tone="warning" /> : null}
              {account.tags.map((t) => (
                <Badge key={t.id} label={t.name} tone="brand" />
              ))}
            </View>
          </View>
        )}
      </Card>

      {account.kind === "ledger" ? (
        <>
          <HoldingsCard account={account} />
          <TransactionsCard account={account} />
        </>
      ) : (
        <ValuationsCard account={account} />
      )}

      <ConfirmDialog
        visible={deleting}
        title={`Delete ${account.name}?`}
        message="This deletes the account with all its transactions, valuations and imports. It can't be undone."
        confirmLabel="Delete account"
        destructive
        loading={remove.isPending}
        error={isApiError(remove.error) ? remove.error : null}
        onCancel={() => setDeleting(false)}
        onConfirm={() =>
          remove.mutate(account.id, {
            onSuccess: () => {
              setDeleting(false);
              router.replace("/accounts");
            },
          })
        }
      />
    </Screen>
  );
}
