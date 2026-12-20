import type { ImportField, ImportPreview, ImportRow, ImportRowStatus } from "@fireplan/api-client";
import { Link, router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Linking, Text, View } from "react-native";

import { API_BASE_URL } from "@/api/client";
import {
  useAccounts,
  useCommitImport,
  useCreateImportInstruments,
  useDiscardImport,
  useImportOptions,
  useImportPreview,
  useInstruments,
  useMapImportInstrument,
  useUndoImport,
} from "@/api/portfolio";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  ConfirmDialog,
  DataTable,
  ErrorState,
  LoadingState,
  Notice,
  Screen,
  SegmentedControl,
  Select,
  Stat,
} from "@/components";
import { rowCount } from "@/features/imports/counts";
import { formatDate } from "@/lib/dates";
import { IMPORT_FIELD_LABELS, IMPORT_STATUS_LABELS, TX_TYPE_LABELS } from "@/lib/labels";
import { formatMoney, formatQuantity } from "@/lib/money";

const STATUS_TONE: Record<ImportRowStatus, "success" | "neutral" | "warning" | "danger"> = {
  new: "success",
  duplicate: "neutral",
  unmapped: "warning",
  error: "danger",
};
const DATE_FORMATS = [
  { value: "auto", label: "Detect (UK day/month first)" },
  { value: "%Y-%m-%d", label: "2025-01-31" },
  { value: "%d/%m/%Y", label: "31/01/2025" },
  { value: "%d/%m/%y", label: "31/01/25" },
  { value: "%d-%m-%Y", label: "31-01-2025" },
  { value: "%d %b %Y", label: "31 Jan 2025" },
  { value: "%m/%d/%Y", label: "01/31/2025 (US)" },
];

export default function ImportPreviewScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const preview = useImportPreview(id);
  const accounts = useAccounts();

  if (preview.isPending) return <Screen title="Import"><LoadingState /></Screen>;
  if (preview.isError) {
    return (
      <Screen title="Import">
        <ErrorState error={preview.error} onRetry={() => void preview.refetch()} />
        <Link href="/imports" className="text-brand-700">Back to imports</Link>
      </Screen>
    );
  }
  const data = preview.data;
  const account = accounts.data?.find((a) => a.id === data.batch.account_id);
  const editable = data.batch.status !== "committed";

  return (
    <Screen title={data.batch.filename} subtitle={`Import into ${account?.name ?? "…"}`}>
      <SummaryCard preview={data} />
      {editable ? <ColumnsCard preview={data} /> : null}
      {editable && data.unmapped.length ? <UnmappedCard preview={data} /> : null}
      <RowsCard preview={data} />
    </Screen>
  );
}

function SummaryCard({ preview }: { preview: ImportPreview }) {
  const { batch } = preview;
  const commit = useCommitImport(batch.id);
  const undo = useUndoImport(batch.id);
  const discard = useDiscardImport();
  const [skip, setSkip] = useState(false);
  const [confirm, setConfirm] = useState<"undo" | "discard" | null>(null);
  const blocking = rowCount(batch, "error") + rowCount(batch, "unmapped");
  const editable = batch.status !== "committed";

  return (
    <Card
      title="Summary"
      action={<Badge label={batch.status} tone={batch.status === "committed" ? "success" : batch.status === "staged" ? "warning" : "neutral"} />}
    >
      <View className="gap-4">
        <View className="flex-row flex-wrap gap-8">
          <Stat label="New" value={String(rowCount(batch, "new"))} />
          <Stat label="Duplicates" value={String(rowCount(batch, "duplicate"))} hint="Always skipped" />
          <Stat label="Unmapped" value={String(rowCount(batch, "unmapped"))} />
          <Stat label="Errors" value={String(rowCount(batch, "error"))} />
          {batch.status === "committed" ? <Stat label="In ledger" value={String(batch.transactions)} /> : null}
        </View>
        {batch.committed_at && batch.status === "committed" ? (
          <Text className="text-sm text-slate-500">Committed {formatDate(batch.committed_at)}.</Text>
        ) : null}
        {commit.error ? <Notice tone="error" message={commit.error.message} /> : null}
        {undo.error ? <Notice tone="error" message={undo.error.message} /> : null}
        {commit.isSuccess && batch.status === "committed" ? (
          <Notice tone="success" message={`Added ${commit.data.created} transactions. Valuations update in the background.`} />
        ) : null}
        {editable ? (
          <View className="gap-3">
            {blocking > 0 ? (
              <Checkbox
                label={
                  blocking === 1
                    ? "Skip the row with an error or unmapped instrument"
                    : `Skip the ${blocking} rows with errors or unmapped instruments`
                }
                checked={skip}
                onChange={setSkip}
              />
            ) : null}
            <View className="flex-row flex-wrap gap-3">
              <Button
                title={`Commit ${rowCount(batch, "new")} transactions`}
                disabled={rowCount(batch, "new") === 0 || (blocking > 0 && !skip)}
                loading={commit.isPending}
                onPress={() => commit.mutate(skip)}
              />
              <Button title="Discard import" variant="secondary" onPress={() => setConfirm("discard")} />
            </View>
          </View>
        ) : (
          <Button title="Undo this import" variant="secondary" className="self-start" onPress={() => setConfirm("undo")} />
        )}
        <Button
          title="Download original file"
          variant="ghost"
          size="sm"
          className="self-start"
          onPress={() => void Linking.openURL(`${API_BASE_URL}/api/imports/${batch.id}/raw`)}
        />
      </View>
      <ConfirmDialog
        visible={confirm !== null}
        title={confirm === "undo" ? "Undo this import?" : "Discard this import?"}
        message={
          confirm === "undo"
            ? `This removes the ${batch.transactions} transactions it added, including any you edited since. You can commit it again later.`
            : "This deletes the staged rows and the stored file."
        }
        confirmLabel={confirm === "undo" ? "Undo import" : "Discard"}
        destructive
        loading={undo.isPending || discard.isPending}
        error={confirm === "undo" ? undo.error : discard.error}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm === "undo") undo.mutate(undefined, { onSuccess: () => setConfirm(null) });
          else discard.mutate(batch.id, { onSuccess: () => router.replace("/imports") });
        }}
      />
    </Card>
  );
}

const FIELDS = Object.keys(IMPORT_FIELD_LABELS) as ImportField[];

function ColumnsCard({ preview }: { preview: ImportPreview }) {
  const setOptions = useImportOptions(preview.batch.id);
  const [open, setOpen] = useState(preview.missing_fields.length > 0);
  const [mapping, setMapping] = useState<Partial<Record<ImportField, string>>>(preview.mapping);
  const [dateFormat, setDateFormat] = useState(preview.date_format ?? "auto");
  const headerOptions = preview.headers.filter(Boolean).map((h) => ({ value: h, label: h }));

  return (
    <Card
      title="Columns"
      description="Which column holds each field. Required: date, type and amount."
      action={<Button title={open ? "Hide" : "Change"} size="sm" variant="secondary" onPress={() => setOpen(!open)} />}
    >
      {preview.missing_fields.length ? (
        <Notice
          tone="warning"
          className="mb-3"
          message={`No column found for: ${preview.missing_fields.map((f) => IMPORT_FIELD_LABELS[f]).join(", ")}.`}
        />
      ) : null}
      {open ? (
        <View className="gap-3">
          <View className="flex-row flex-wrap gap-4">
            {FIELDS.map((field) => (
              <Select
                key={field}
                label={IMPORT_FIELD_LABELS[field]}
                value={mapping[field] ?? ""}
                options={headerOptions}
                allowEmpty
                placeholder="(none)"
                onChange={(header) => setMapping((m) => ({ ...m, [field]: header }))}
                onClear={() =>
                  setMapping((m) => {
                    const next = { ...m };
                    delete next[field];
                    return next;
                  })
                }
                className="min-w-[180px] flex-1"
              />
            ))}
          </View>
          <SegmentedControl
            label="Date format"
            options={DATE_FORMATS.slice(0, 4)}
            value={DATE_FORMATS.slice(0, 4).some((d) => d.value === dateFormat) ? dateFormat : "auto"}
            onChange={setDateFormat}
          />
          <Select label="Other date formats" value={dateFormat} options={DATE_FORMATS} onChange={setDateFormat} />
          {setOptions.error ? <Notice tone="error" message={setOptions.error.message} /> : null}
          <Button
            title="Re-read the file"
            className="self-start"
            loading={setOptions.isPending}
            onPress={() =>
              setOptions.mutate({
                mapping: mapping as Record<ImportField, string>,
                date_format: dateFormat === "auto" ? null : dateFormat,
              })
            }
          />
        </View>
      ) : (
        <Text className="text-sm text-slate-600">
          {FIELDS.filter((f) => preview.mapping[f])
            .map((f) => `${IMPORT_FIELD_LABELS[f]} ← ${preview.mapping[f]}`)
            .join(" · ")}
        </Text>
      )}
    </Card>
  );
}

function UnmappedCard({ preview }: { preview: ImportPreview }) {
  const instruments = useInstruments();
  const map = useMapImportInstrument(preview.batch.id);
  const createAll = useCreateImportInstruments(preview.batch.id);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const withIsin = preview.unmapped.filter((u) => u.isin).length;
  const instrumentOptions = (instruments.data ?? []).map((i) => ({ value: i.id, label: `${i.name} (${i.currency})` }));

  return (
    <Card
      title="Unmapped instruments"
      description="Tell fireplan which instrument each symbol or ISIN is. The mapping is remembered for future imports."
    >
      <View className="gap-4">
        {withIsin ? (
          <View className="gap-2">
            <Button
              title={`Create instruments for ${withIsin} ISIN${withIsin === 1 ? "" : "s"}`}
              className="self-start"
              loading={createAll.isPending}
              onPress={() => createAll.mutate()}
            />
            <Text className="text-sm text-slate-500">
              Known ETFs get their details from the catalogue; others are created with manual prices; check them on the Instruments page.
            </Text>
            {createAll.error ? <Notice tone="error" message={createAll.error.message} /> : null}
          </View>
        ) : null}
        {map.error ? <Notice tone="error" message={map.error.message} /> : null}
        {preview.unmapped.map((u) => (
          <View key={u.key} className="flex-row flex-wrap items-end gap-3 border-t border-slate-100 pt-3">
            <View className="min-w-[200px] flex-1 gap-0.5">
              <Text className="text-base font-medium text-slate-900">{u.key}</Text>
              <Text className="text-sm text-slate-500">
                {[u.name, u.symbol && u.symbol !== u.key ? u.symbol : null, `${u.rows} row${u.rows === 1 ? "" : "s"}`]
                  .filter(Boolean)
                  .join(" · ")}
              </Text>
            </View>
            <Select
              label="Instrument"
              value={choice[u.key] ?? ""}
              options={instrumentOptions}
              onChange={(value) => setChoice((c) => ({ ...c, [u.key]: value }))}
              className="min-w-[220px] flex-1"
            />
            <Button
              title="Map"
              disabled={!choice[u.key]}
              loading={map.isPending && map.variables.key === u.key}
              onPress={() => {
                const instrumentId = choice[u.key];
                if (instrumentId) map.mutate({ key: u.key, instrument_id: instrumentId });
              }}
            />
          </View>
        ))}
        <Link href="/instruments" className="text-sm text-brand-700">
          Missing an instrument? Add it on the Instruments page.
        </Link>
      </View>
    </Card>
  );
}

function RowsCard({ preview }: { preview: ImportPreview }) {
  const instruments = useInstruments();
  const [filter, setFilter] = useState<ImportRowStatus | "all">("all");
  const rows = preview.rows.filter((r) => filter === "all" || r.status === filter);
  const name = (r: ImportRow) =>
    (r.instrument_id && instruments.data?.find((i) => i.id === r.instrument_id)?.name) ||
    (r.data.name as string | null) ||
    (r.data.isin as string | null) ||
    (r.data.symbol as string | null) ||
    "";
  const text = (v: unknown) => (typeof v === "string" ? v : "");

  return (
    <Card title="Rows">
      <View className="gap-3">
        <SegmentedControl
          options={[
            { value: "all", label: `All (${preview.rows.length})` },
            ...(["new", "duplicate", "unmapped", "error"] as const).map((s) => ({
              value: s,
              label: `${IMPORT_STATUS_LABELS[s]} (${rowCount(preview.batch, s)})`,
            })),
          ]}
          value={filter}
          onChange={setFilter}
        />
        <DataTable<ImportRow>
          rows={rows.slice(0, 500)}
          rowKey={(r) => String(r.row_number)}
          minWidth={860}
          empty="No rows."
          columns={[
            { key: "n", title: "#", width: 50, render: (r) => String(r.row_number) },
            {
              key: "status",
              title: "Status",
              width: 110,
              render: (r) => <Badge label={IMPORT_STATUS_LABELS[r.status]} tone={STATUS_TONE[r.status]} />,
            },
            { key: "date", title: "Date", width: 110, render: (r) => (r.data.trade_date ? formatDate(text(r.data.trade_date)) : "") },
            {
              key: "type",
              title: "Type",
              width: 120,
              render: (r) => TX_TYPE_LABELS[r.data.type as keyof typeof TX_TYPE_LABELS] ?? "",
            },
            { key: "inst", title: "Instrument", render: name },
            { key: "qty", title: "Units", width: 90, align: "right", render: (r) => (r.data.quantity ? formatQuantity(text(r.data.quantity)) : "") },
            {
              key: "amount",
              title: "Amount",
              width: 120,
              align: "right",
              render: (r) => (r.data.amount ? formatMoney(text(r.data.amount), text(r.data.currency) || "GBP") : ""),
            },
            { key: "msg", title: "Note", width: 220, render: (r) => r.message ?? "" },
          ]}
        />
        {rows.length > 500 ? <Text className="text-sm text-slate-500">Showing the first 500 rows.</Text> : null}
      </View>
    </Card>
  );
}
