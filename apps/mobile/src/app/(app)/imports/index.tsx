import { router } from "expo-router";
import { useState } from "react";
import { Text, View } from "react-native";

import { useAccounts, useImports, useUploadImport } from "@/api/portfolio";
import {
  Badge,
  Button,
  Card,
  EmptyRow,
  ErrorState,
  FilePicker,
  ListRow,
  LoadingState,
  Notice,
  Screen,
  Select,
  type PickedFile,
} from "@/components";
import { rowCount } from "@/features/imports/counts";
import { uploadProblem } from "@/features/imports/limits";
import { formatDate } from "@/lib/dates";
import { IMPORT_SOURCE_LABELS } from "@/lib/labels";

const IMPORT_STATUS_TONE = { staged: "warning", committed: "success", undone: "neutral" } as const;

export default function ImportsScreen() {
  const accounts = useAccounts();
  const imports = useImports();
  const upload = useUploadImport();
  const [accountId, setAccountId] = useState("");
  const [files, setFiles] = useState<PickedFile[]>([]);
  const problem = uploadProblem(files);
  const ledgerAccounts = (accounts.data ?? []).filter((a) => a.kind === "ledger");
  const accountName = (id: string) => accounts.data?.find((a) => a.id === id)?.name ?? "Deleted account";

  return (
    <Screen title="Imports" subtitle="Bring in transactions from broker exports. Nothing is added until you commit.">
      <Card
        title="Upload files"
        description="AJ Bell and Hargreaves Lansdown (HL) transaction-history and holdings exports, and Interactive Brokers (IBKR) Flex Query XML statements, are recognised automatically; holdings files and IBKR statements check the account's units and cash against the broker's. For other CSVs, columns are matched by name (date, type, ISIN or symbol, quantity, price, amount, currency, ID); you can change the matching in the preview. Choose several files of one kind (e.g. a year each) to preview and import them together: rows in more than one file are imported once."
      >
        <View className="gap-4">
          <Select
            label="Into account"
            value={accountId}
            options={ledgerAccounts.map((a) => ({ value: a.id, label: a.name }))}
            onChange={setAccountId}
            hint={ledgerAccounts.length ? undefined : "Add an account that tracks transactions first."}
          />
          <FilePicker
            label="Files"
            accept=".csv,text/csv,.xml,application/xml,text/xml"
            files={files}
            onPick={setFiles}
            multiple
            hint="CSV exports (UTF-8 or Windows-1252) or IBKR Flex Query XML files, all of one kind, up to 5 MB each. Holdings exports go one at a time."
          />
          {problem ? <Notice tone="error" message={problem} /> : null}
          {upload.error ? <Notice tone="error" message={upload.error.message} /> : null}
          <Button
            title="Upload and preview"
            className="self-start"
            disabled={!accountId || files.length === 0 || problem !== null}
            loading={upload.isPending}
            onPress={() =>
              upload.mutate(
                { accountId, files },
                { onSuccess: (preview) => router.push(`/imports/${preview.batch.id}`) },
              )
            }
          />
        </View>
      </Card>

      <Card title="History">
        {imports.isPending ? (
          <LoadingState />
        ) : imports.isError ? (
          <ErrorState error={imports.error} onRetry={() => void imports.refetch()} />
        ) : imports.data.length === 0 ? (
          <EmptyRow message="No imports yet." />
        ) : (
          <View>
            {imports.data.map((batch, index) => (
              <ListRow
                key={batch.id}
                last={index === imports.data.length - 1}
                title={batch.files.length > 1 ? `${batch.filename} + ${batch.files.length - 1} more` : batch.filename}
                subtitle={`${accountName(batch.account_id)} · ${IMPORT_SOURCE_LABELS[batch.source]} · ${batch.origin === "sync" ? "synced" : "uploaded"} ${formatDate(batch.created_at)} · ${rowCount(batch, "new")} new, ${rowCount(batch, "duplicate")} duplicates`}
                badges={
                  <>
                    <Badge label={batch.status} tone={IMPORT_STATUS_TONE[batch.status]} />
                    {batch.origin === "sync" ? (
                      <Badge
                        label={batch.status === "staged" ? "Sync needs review" : "IBKR sync"}
                        tone={batch.status === "staged" ? "warning" : "brand"}
                      />
                    ) : null}
                  </>
                }
                actions={
                  <>
                    {batch.status === "committed" ? (
                      <Text className="text-sm text-slate-500">{batch.transactions} transactions</Text>
                    ) : null}
                    <Button title="Open" size="sm" variant="secondary" onPress={() => router.push(`/imports/${batch.id}`)} />
                  </>
                }
              />
            ))}
          </View>
        )}
      </Card>
    </Screen>
  );
}
