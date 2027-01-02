import type { HouseholdImport } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useExportHousehold, useImportHousehold } from "@/api/queries";
import { Button, Card, FilePicker, Notice } from "@/components";
import type { PickedFile } from "@/components/FilePicker";
import { useIsAdmin } from "@/features/auth/me-context";
import { downloadBlob } from "@/lib/download";

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function importedMessage(r: HouseholdImport): string {
  return (
    `Imported ${plural(r.accounts, "account")}, ${plural(r.transactions, "transaction")}, ` +
    `${plural(r.instruments, "instrument")}, ${plural(r.people, "person", "people")}, ` +
    `${plural(r.import_batches, "import")} and ${plural(r.scenarios, "scenario")}. ` +
    "Values are being recalculated."
  );
}

/** JSON export and import of the whole household (#43). */
export function BackupSection() {
  const isAdmin = useIsAdmin();
  if (!isAdmin) {
    return (
      <Card title="Export and import">
        <Notice message="Only household admins can export or import the household." />
      </Card>
    );
  }
  return <AdminBackup />;
}

function AdminBackup() {
  const exporter = useExportHousehold(downloadBlob);
  const importer = useImportHousehold();
  const [file, setFile] = useState<PickedFile | null>(null);

  return (
    <Card
      title="Export and import"
      description="Download all of the household's data as one JSON file, or fill a new, empty household from one. For full server backups, see docs/backup.md (pg_dump)."
    >
      <View className="gap-5">
        <View className="gap-2">
          <Text className="text-sm text-slate-700">
            The file holds people, accounts, transactions, instruments and prices, imports with their original
            files, and planner scenarios. It leaves out sign-ins, invitations and IBKR Flex tokens. It holds
            your whole financial history in plain text, so keep it somewhere safe.
          </Text>
          <View className="flex-row">
            <Button title="Export household" onPress={() => exporter.mutate()} loading={exporter.isPending} />
          </View>
          {exporter.error ? <Notice tone="error" message={exporter.error.message} /> : null}
          {exporter.data ? <Notice tone="success" message={`Downloaded ${exporter.data}.`} /> : null}
        </View>

        <View className="gap-2 border-t border-slate-100 pt-4">
          <FilePicker
            label="Import a household export"
            accept=".json,application/json"
            files={file ? [file] : []}
            onPick={(picked) => {
              setFile(picked[0] ?? null);
              importer.reset();
            }}
            hint="Only into a household with no data yet: nothing is merged. The household's name and base currency come from the file."
          />
          <View className="flex-row">
            <Button
              title="Import"
              variant="secondary"
              disabled={!file}
              loading={importer.isPending}
              onPress={() => {
                if (file) importer.mutate(file, { onSuccess: () => setFile(null) });
              }}
            />
          </View>
          {importer.error ? <Notice tone="error" message={importer.error.message} /> : null}
          {importer.data ? <Notice tone="success" message={importedMessage(importer.data)} /> : null}
          {importer.data && importer.data.needs_credentials.length > 0 ? (
            <Notice
              tone="warning"
              message={`Enter the credentials again for ${importer.data.needs_credentials.join(", ")} (Providers, above): exports never include them.`}
            />
          ) : null}
        </View>
      </View>
    </Card>
  );
}
