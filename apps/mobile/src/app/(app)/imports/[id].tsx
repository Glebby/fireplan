import type { ImportEffect, ImportField, ImportPreview, ImportRow, ImportRowStatus } from "@fireplan/api-client";
import { Link, router, useLocalSearchParams } from "expo-router";
import { useState } from "react";
import { Linking, Text, View } from "react-native";

import { API_BASE_URL } from "@/api/client";
import {
  useAccounts,
  useAddImportFiles,
  useCommitImport,
  useCreateImportInstruments,
  useDiscardImport,
  useImportOptions,
  useImportPreview,
  useInstruments,
  useMapImportInstrument,
  useRemoveImportFile,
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
  FilePicker,
  ListRow,
  LoadingState,
  Notice,
  Screen,
  SegmentedControl,
  Select,
  Stat,
  type PickedFile,
} from "@/components";
import { rowCount } from "@/features/imports/counts";
import { uploadProblem } from "@/features/imports/limits";
import { formatDate } from "@/lib/dates";
import {
  IMPORT_FIELD_LABELS,
  IMPORT_SOURCE_LABELS,
  IMPORT_STATUS_LABELS,
  SNAPSHOT_SOURCES,
  SNAPSHOT_STATUS_LABELS,
  TX_TYPE_LABELS,
  options,
} from "@/lib/labels";
import { compareDecimal, formatMoney, formatPrice, formatQuantity, subtractDecimal } from "@/lib/money";

const STATUS_TONE: Record<ImportRowStatus, "success" | "neutral" | "warning" | "danger"> = {
  new: "success",
  duplicate: "neutral",
  unmapped: "warning",
  error: "danger",
  ignored: "neutral",
  held: "warning",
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
    <Screen title={importTitle(data)} subtitle={`Import into ${account?.name ?? "…"}`}>
      <SummaryCard preview={data} />
      <FilesCard preview={data} />
      {data.effect ? <EffectCard preview={data} effect={data.effect} /> : null}
      {editable ? <ColumnsCard preview={data} /> : null}
      {editable && data.unmapped.length ? <UnmappedCard preview={data} /> : null}
      {editable && data.mapped.length ? <MappedCard preview={data} /> : null}
      <RowsCard preview={data} />
    </Screen>
  );
}

/** Each file's name, with its position when another file has the same name (as the API does). */
function fileLabels(files: ImportPreview["batch"]["files"]): Map<string, string> {
  const counts = new Map<string, number>();
  for (const f of files) counts.set(f.filename, (counts.get(f.filename) ?? 0) + 1);
  return new Map(
    files.map((f, i) => [f.id, (counts.get(f.filename) ?? 0) > 1 ? `${f.filename} (#${i + 1})` : f.filename]),
  );
}

function importTitle(preview: ImportPreview): string {
  const { files, filename } = preview.batch;
  return files.length > 1 ? `${filename} + ${files.length - 1} more` : filename;
}

/** The batch's files: download each; while staged, add more of the same kind or remove one. */
function FilesCard({ preview }: { preview: ImportPreview }) {
  const { batch } = preview;
  const add = useAddImportFiles(batch.id);
  const remove = useRemoveImportFile(batch.id);
  const [picked, setPicked] = useState<PickedFile[]>([]);
  const editable = batch.status !== "committed";
  const canAdd = editable && !SNAPSHOT_SOURCES.has(batch.source);
  const several = batch.files.length > 1;
  const labels = fileLabels(batch.files);
  const problem = uploadProblem(picked, batch.files.length);
  return (
    <Card
      title={several ? `Files (${batch.files.length})` : "File"}
      description={
        several
          ? "The preview combines every file's rows. Rows in more than one file are imported once."
          : undefined
      }
    >
      <View className="gap-4">
        <View>
          {batch.files.map((f, index) => (
            <ListRow
              key={f.id}
              last={index === batch.files.length - 1}
              title={labels.get(f.id) ?? f.filename}
              subtitle={`${f.rows} row${f.rows === 1 ? "" : "s"}`}
              actions={
                <>
                  <Button
                    title="Download"
                    size="sm"
                    variant="ghost"
                    onPress={() => void Linking.openURL(`${API_BASE_URL}/api/imports/${batch.id}/files/${f.id}/raw`)}
                  />
                  {editable && several ? (
                    <Button
                      title="Remove"
                      size="sm"
                      variant="secondary"
                      loading={remove.isPending && remove.variables === f.id}
                      onPress={() => remove.mutate(f.id)}
                    />
                  ) : null}
                </>
              }
            />
          ))}
        </View>
        {remove.error ? <Notice tone="error" message={remove.error.message} /> : null}
        {canAdd ? (
          <View className="gap-3">
            <FilePicker
              label="Add files"
              accept=".csv,text/csv,.xml,application/xml,text/xml"
              files={picked}
              onPick={setPicked}
              multiple
              hint={`More files in the same format (${IMPORT_SOURCE_LABELS[batch.source]}), e.g. other years.`}
            />
            {problem ? <Notice tone="error" message={problem} /> : null}
            {add.error ? <Notice tone="error" message={add.error.message} /> : null}
            <Button
              title="Add to this import"
              variant="secondary"
              className="self-start"
              disabled={picked.length === 0 || problem !== null}
              loading={add.isPending}
              onPress={() => add.mutate(picked, { onSuccess: () => setPicked([]) })}
            />
          </View>
        ) : null}
      </View>
    </Card>
  );
}

function SummaryCard({ preview }: { preview: ImportPreview }) {
  const { batch } = preview;
  const commit = useCommitImport(batch.id);
  const undo = useUndoImport(batch.id);
  const discard = useDiscardImport();
  const [skip, setSkip] = useState(false);
  const [skipHeld, setSkipHeld] = useState(false);
  const [confirm, setConfirm] = useState<"undo" | "discard" | null>(null);
  const blocking = rowCount(batch, "error") + rowCount(batch, "unmapped");
  const editable = batch.status !== "committed";
  const snapshot = SNAPSHOT_SOURCES.has(batch.source);
  const held = rowCount(batch, "held");
  // Held rows (from an import you undid) go back in unless skipped.
  const changes = rowCount(batch, "new") + (skipHeld ? 0 : held);
  const sync = batch.origin === "sync";
  // A holdings file with nothing to change still saves mappings and broker prices. In a sync
  // import, skipping rows is worth a commit too: later syncs remember it.
  const canCommit = snapshot
    ? changes + rowCount(batch, "duplicate") > 0
    : changes > 0 || (sync && ((skipHeld && held > 0) || (skip && blocking > 0)));

  return (
    <Card
      title="Summary"
      action={<Badge label={batch.status} tone={batch.status === "committed" ? "success" : batch.status === "staged" ? "warning" : "neutral"} />}
    >
      <View className="gap-4">
        {batch.origin === "sync" && batch.status === "staged" ? (
          <Notice
            tone="warning"
            title="Fetched by the IBKR sync, not committed"
            message={`${batch.sync_note ?? "The sync couldn't commit this import."} Until it's committed, later syncs add their statements here. Rows you skip (errors, or rows from an import you undid) won't hold up later syncs, but unmapped instruments must be mapped.`}
          />
        ) : null}
        {snapshot ? (
          <Text className="text-sm text-slate-600">
            A holdings file is compared with fireplan&apos;s units and cash on its date. Applying it adds opening positions or
            transfers out where the units differ, sets the cash balance, and saves the broker&apos;s prices for manually priced
            instruments.
          </Text>
        ) : null}
        <View className="flex-row flex-wrap gap-8">
          <Stat label={snapshot ? "Changes" : "New"} value={String(changes)} />
          <Stat
            label={snapshot ? "Match fireplan" : "Duplicates"}
            value={String(rowCount(batch, "duplicate"))}
            hint={snapshot ? "Nothing to change" : "Always skipped"}
          />
          <Stat label="Unmapped" value={String(rowCount(batch, "unmapped"))} />
          <Stat label="Errors" value={String(rowCount(batch, "error"))} />
          {held ? <Stat label="Held" value={String(held)} hint="From an import you undid" /> : null}
          {rowCount(batch, "ignored") ? (
            <Stat label="Ignored" value={String(rowCount(batch, "ignored"))} hint="Never imported" />
          ) : null}
          {batch.status === "committed" ? <Stat label="In ledger" value={String(batch.transactions)} /> : null}
        </View>
        {batch.committed_at && batch.status === "committed" ? (
          <Text className="text-sm text-slate-500">Committed {formatDate(batch.committed_at)}.</Text>
        ) : null}
        {commit.error ? <Notice tone="error" message={commit.error.message} /> : null}
        {undo.error ? <Notice tone="error" message={undo.error.message} /> : null}
        {commit.isSuccess && batch.status === "committed" ? (
          <Notice
            tone="success"
            message={`Added ${commit.data.created} transactions${commit.data.prices_recorded ? ` and ${commit.data.prices_recorded} prices` : ""}. Valuations update in the background.`}
          />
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
            {held > 0 ? (
              <Checkbox
                label={
                  held === 1
                    ? "Leave out the row from an import you undid (for good)"
                    : `Leave out the ${held} rows from an import you undid (for good)`
                }
                checked={skipHeld}
                onChange={setSkipHeld}
              />
            ) : null}
            <View className="flex-row flex-wrap gap-3">
              <Button
                title={snapshot ? `Apply ${changes} change${changes === 1 ? "" : "s"}` : `Commit ${changes} transactions`}
                disabled={!canCommit || (blocking > 0 && !skip)}
                loading={commit.isPending}
                onPress={() => commit.mutate({ skipInvalid: skip, skipHeld })}
              />
              <Button title="Discard import" variant="secondary" onPress={() => setConfirm("discard")} />
            </View>
          </View>
        ) : (
          <Button title="Undo this import" variant="secondary" className="self-start" onPress={() => setConfirm("undo")} />
        )}
      </View>
      <ConfirmDialog
        visible={confirm !== null}
        title={confirm === "undo" ? "Undo this import?" : "Discard this import?"}
        message={
          confirm === "undo"
            ? `This removes the ${batch.transactions} transactions it added, including any you edited since. You can commit it again later.`
            : `This deletes the staged rows and the stored file${batch.files.length > 1 ? "s" : ""}.`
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

function EffectCard({ preview, effect }: { preview: ImportPreview; effect: ImportEffect }) {
  const instruments = useInstruments();
  const base = effect.base_currency;
  const change = subtractDecimal(effect.value_after, effect.value_before);
  const signed = (v: string) => (compareDecimal(v, "0") > 0 ? "+" : "") + formatMoney(v, base);
  const cash = (rows: ImportEffect["cash_after"]) =>
    rows.length ? rows.map((c) => formatMoney(c.amount, c.currency)).join(" · ") : formatMoney("0", base);
  const name = (id: string) => instruments.data?.find((i) => i.id === id)?.name ?? "…";
  const newRows = rowCount(preview.batch, "new");

  return (
    <Card
      title="Effect on the account"
      description={`Calculated value at the latest prices on ${formatDate(effect.as_of)}, now and after committing the ${newRows} new row${newRows === 1 ? "" : "s"}.`}
    >
      <View className="gap-4">
        <View className="flex-row flex-wrap gap-8">
          <Stat label="Value now" value={formatMoney(effect.value_before, base)} />
          <Stat
            label="After import"
            value={formatMoney(effect.value_after, base)}
            hint={effect.estimated ? "Estimate: some funds lack a market price" : undefined}
          />
          <Stat label="Change" value={signed(change)} />
          <Stat
            label="Cash after"
            value={effect.cash_tracked_from_after ? cash(effect.cash_after) : "Not tracked"}
            hint={
              effect.cash_tracked_from_after
                ? `Tracked since ${formatDate(effect.cash_tracked_from_after)}`
                : "No deposits or cash balance: buys count as money paid in"
            }
          />
        </View>
        {effect.warnings.map((w) => (
          <Notice key={w} tone="warning" message={w} />
        ))}
        {effect.positions.length ? (
          <DataTable<ImportEffect["positions"][number]>
            rows={effect.positions}
            rowKey={(p) => p.instrument_id}
            minWidth={560}
            empty="No holdings."
            columns={[
              { key: "inst", title: "Instrument", render: (p) => name(p.instrument_id) },
              { key: "before", title: "Units now", width: 110, align: "right", render: (p) => formatQuantity(p.quantity_before) },
              { key: "after", title: "Units after", width: 110, align: "right", render: (p) => formatQuantity(p.quantity_after) },
              {
                key: "value",
                title: "Value after",
                width: 130,
                align: "right",
                render: (p) => {
                  if (p.value_after_base == null) return "—";
                  const value = formatMoney(p.value_after_base, base);
                  const note =
                    p.priced_by === "trade"
                      ? `trade price${p.price_date ? `, ${formatDate(p.price_date)}` : ""}`
                      : p.priced_by === "book_cost"
                        ? "book cost"
                        : null;
                  return note ? (
                    <View className="items-end">
                      <Text className="text-sm text-slate-900">{value}</Text>
                      <Text className="text-xs text-amber-700">{note}</Text>
                    </View>
                  ) : (
                    value
                  );
                },
              },
            ]}
          />
        ) : null}
      </View>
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
  const generic = preview.batch.source === "generic_csv";
  const formatPicker = (
    <Select
      label="File format"
      value={preview.batch.source}
      options={options(IMPORT_SOURCE_LABELS)}
      onChange={(source) => {
        if (source !== preview.batch.source) setOptions.mutate({ source });
      }}
      hint="Detected from the file's header."
      className="mb-3 max-w-[360px]"
    />
  );

  if (!generic) {
    return (
      <Card title="Format">
        {formatPicker}
        {setOptions.error ? <Notice tone="error" message={setOptions.error.message} /> : null}
        <Text className="text-sm text-slate-600">
          {preview.batch.source === "ibkr"
            ? "An IBKR statement has a fixed layout, so there are no columns to match. Instruments are identified by ISIN and exchange ticker; map any unknown one below and fireplan remembers it. The statement's positions and cash are compared with the ledger under the effect."
            : "This broker export has a fixed layout, so there are no columns to match. Instruments are identified by name (and ticker, when the file has one); map each one below and fireplan remembers it for the broker's next export."}
        </Text>
      </Card>
    );
  }

  return (
    <Card
      title="Format and columns"
      description="Which column holds each field. Required: date, type and amount."
      action={<Button title={open ? "Hide" : "Change"} size="sm" variant="secondary" onPress={() => setOpen(!open)} />}
    >
      {formatPicker}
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
  const creatable = preview.unmapped.filter((u) => u.create_default).length;
  const creating = (key: string | null) =>
    createAll.isPending && (key === null ? createAll.variables === undefined : createAll.variables?.[0] === key);
  const instrumentOptions = (instruments.data ?? []).map((i) => ({ value: i.id, label: `${i.name} (${i.currency})` }));

  return (
    <Card
      title="Unmapped instruments"
      description="Tell fireplan which instrument each name, symbol or ISIN is. The mapping is remembered for future imports."
    >
      <View className="gap-4">
        {creatable ? (
          <View className="gap-2">
            <Button
              title={`Create ${creatable} instrument${creatable === 1 ? "" : "s"}`}
              className="self-start"
              loading={creating(null)}
              onPress={() => createAll.mutate(undefined)}
            />
            <Text className="text-sm text-slate-500">
              For entries with an ISIN or exchange ticker, and names nothing resembles. Known ETFs get their details from the
              catalogue, others from an online listing when one is found (unless lookups are off in Settings), and the rest
              are named after the file. Asset classes not from the catalogue are guessed from the name: check them on the
              Instruments page. Names with suggestions are left for you to confirm or create one by one.
            </Text>
          </View>
        ) : null}
        {createAll.error ? <Notice tone="error" message={createAll.error.message} /> : null}
        {map.error ? <Notice tone="error" message={map.error.message} /> : null}
        {preview.unmapped.map((u) => (
          <View key={u.key} className="gap-2 border-t border-slate-100 pt-3">
            <View className="flex-row flex-wrap items-end gap-3">
              <View className="min-w-[200px] flex-1 gap-0.5">
                <Text className="text-base font-medium text-slate-900">{u.key}</Text>
                <Text className="text-sm text-slate-500">
                  {[
                    u.name && u.name !== u.key ? u.name : null,
                    u.symbol && u.symbol !== u.key ? u.symbol : null,
                    u.ticker ? `${u.exchange ? `${u.exchange}:` : ""}${u.ticker}` : null,
                    `${u.rows} row${u.rows === 1 ? "" : "s"}`,
                  ]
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
                loading={
                  map.isPending && map.variables.key === u.key && !map.variables.catalogue_ticker && !map.variables.online
                }
                onPress={() => {
                  const instrumentId = choice[u.key];
                  if (instrumentId) map.mutate({ key: u.key, instrument_id: instrumentId });
                }}
              />
              <Button
                title="Create new"
                variant="secondary"
                accessibilityLabel={`Create a new instrument for ${u.key}`}
                loading={creating(u.key)}
                onPress={() => createAll.mutate([u.key])}
              />
            </View>
            {u.suggestions.some((s) => s.source !== "online") ? (
              <View className="flex-row flex-wrap items-center gap-2">
                <Text className="text-sm text-slate-500">Looks like:</Text>
                {u.suggestions.filter((s) => s.source !== "online").map((s) => (
                  <Button
                    key={s.instrument_id ?? s.catalogue_ticker ?? s.name}
                    size="sm"
                    variant="secondary"
                    title={`${s.name} (${[s.catalogue_ticker, s.currency].filter(Boolean).join(", ")}) · ${s.score}%`}
                    accessibilityLabel={
                      s.catalogue_ticker
                        ? `Add ${s.name} from the catalogue and map ${u.key} to it`
                        : `Map ${u.key} to ${s.name}`
                    }
                    loading={
                      map.isPending &&
                      map.variables.key === u.key &&
                      (map.variables.instrument_id ?? map.variables.catalogue_ticker) ===
                        (s.instrument_id ?? s.catalogue_ticker)
                    }
                    onPress={() =>
                      map.mutate(
                        s.instrument_id
                          ? { key: u.key, instrument_id: s.instrument_id }
                          : { key: u.key, catalogue_ticker: s.catalogue_ticker },
                      )
                    }
                  />
                ))}
              </View>
            ) : null}
            {u.suggestions.some((s) => s.source === "online") ? (
              <View className="gap-1.5">
                <Text className="text-sm text-slate-500">Found online (creates the instrument, asset class guessed):</Text>
                {u.suggestions
                  .filter((s) => s.source === "online" && s.provider && s.symbol)
                  .map((s) => (
                    <View key={`${s.provider}:${s.symbol}`} className="flex-row flex-wrap items-center gap-2">
                      <Badge label="Online" tone="brand" />
                      <Button
                        size="sm"
                        variant="secondary"
                        title={`${s.name} (${[s.ticker, s.exchange, s.currency, s.isin].filter(Boolean).join(" · ")}) · ${s.score}%`}
                        accessibilityLabel={`Create ${s.name} (${s.symbol}) from the online listing and map ${u.key} to it`}
                        loading={map.isPending && map.variables.key === u.key && map.variables.online?.symbol === s.symbol}
                        onPress={() => {
                          if (s.provider && s.symbol) {
                            map.mutate({ key: u.key, online: { provider: s.provider, symbol: s.symbol } });
                          }
                        }}
                      />
                    </View>
                  ))}
              </View>
            ) : null}
          </View>
        ))}
        <Link href="/instruments" className="text-sm text-brand-700">
          Missing an instrument? Add it on the Instruments page.
        </Link>
      </View>
    </Card>
  );
}

function MappedCard({ preview }: { preview: ImportPreview }) {
  const instruments = useInstruments();
  const map = useMapImportInstrument(preview.batch.id);
  const create = useCreateImportInstruments(preview.batch.id);
  const [editing, setEditing] = useState<string | null>(null);
  const [choice, setChoice] = useState("");
  const instrumentOptions = (instruments.data ?? []).map((i) => ({ value: i.id, label: `${i.name} (${i.currency})` }));
  const name = (id: string) => instruments.data?.find((i) => i.id === id)?.name ?? "…";
  const flagged = preview.mapped.filter((m) => m.warning).length;

  return (
    <Card
      title="Mapped instruments"
      description="Which instrument each name in this file was matched to. If one is wrong, change it: the new mapping is remembered for future imports."
      action={flagged ? <Badge label={`${flagged} to check`} tone="warning" /> : undefined}
    >
      <View className="gap-3">
        {map.error ? <Notice tone="error" message={map.error.message} /> : null}
        {create.error ? <Notice tone="error" message={create.error.message} /> : null}
        {preview.mapped.map((m) => (
          <View key={m.key} className="gap-2 border-t border-slate-100 pt-3">
            <View className="flex-row flex-wrap items-center gap-3">
              <View className="min-w-[200px] flex-1 gap-0.5">
                <Text className="text-base font-medium text-slate-900">{m.key}</Text>
                <Text className="text-sm text-slate-500">
                  {`→ ${name(m.instrument_id)} · ${m.rows} row${m.rows === 1 ? "" : "s"} · ${m.remembered ? "saved mapping" : "matched by ISIN or ticker"}`}
                </Text>
              </View>
              <Button
                title={editing === m.key ? "Cancel" : "Change"}
                size="sm"
                variant="secondary"
                accessibilityLabel={editing === m.key ? `Cancel changing ${m.key}` : `Change the instrument for ${m.key}`}
                onPress={() => {
                  setChoice(m.instrument_id);
                  setEditing(editing === m.key ? null : m.key);
                }}
              />
            </View>
            {m.warning ? <Notice tone="warning" message={m.warning} /> : null}
            {editing === m.key ? (
              <View className="flex-row flex-wrap items-end gap-3">
                <Select
                  label="Instrument"
                  value={choice}
                  options={instrumentOptions}
                  onChange={setChoice}
                  className="min-w-[220px] flex-1"
                />
                <Button
                  title="Save"
                  disabled={!choice || choice === m.instrument_id}
                  loading={map.isPending && map.variables.key === m.key}
                  onPress={() => map.mutate({ key: m.key, instrument_id: choice }, { onSuccess: () => setEditing(null) })}
                />
                <Button
                  title="Create new"
                  variant="secondary"
                  accessibilityLabel={`Create a new instrument for ${m.key}`}
                  loading={create.isPending}
                  onPress={() => create.mutate([m.key], { onSuccess: () => setEditing(null) })}
                />
              </View>
            ) : null}
          </View>
        ))}
      </View>
    </Card>
  );
}

function RowsCard({ preview }: { preview: ImportPreview }) {
  return SNAPSHOT_SOURCES.has(preview.batch.source) ? <SnapshotRowsCard preview={preview} /> : <TransactionRowsCard preview={preview} />;
}

function SnapshotRowsCard({ preview }: { preview: ImportPreview }) {
  const instruments = useInstruments();
  const text = (v: unknown) => (typeof v === "string" ? v : "");
  const name = (r: ImportRow) => {
    if (r.data.snapshot === "cash") return `Cash ${text(r.data.currency)}`;
    const mappedTo = r.instrument_id ? instruments.data?.find((i) => i.id === r.instrument_id)?.name : undefined;
    return (
      <View>
        <Text className="text-sm text-slate-900">{text(r.data.name)}</Text>
        {mappedTo && mappedTo !== r.data.name ? <Text className="text-xs text-slate-500">{`→ ${mappedTo}`}</Text> : null}
      </View>
    );
  };
  const units = (r: ImportRow) =>
    r.data.snapshot === "cash"
      ? formatMoney(text(r.data.amount), text(r.data.currency) || "GBP")
      : r.data.quantity
        ? formatQuantity(text(r.data.quantity))
        : "";

  return (
    <Card title="Holdings in the file">
      <DataTable<ImportRow>
        rows={preview.rows}
        rowKey={(r) => String(r.row_number)}
        minWidth={820}
        empty="No rows."
        columns={[
          { key: "n", title: "#", width: 50, render: (r) => String(r.file_row) },
          {
            key: "status",
            title: "Status",
            width: 110,
            render: (r) => <Badge label={SNAPSHOT_STATUS_LABELS[r.status]} tone={STATUS_TONE[r.status]} />,
          },
          { key: "inst", title: "Holding", render: name },
          { key: "ticker", title: "Ticker", width: 80, render: (r) => text(r.data.ticker) },
          { key: "units", title: "Units / cash", width: 120, align: "right", render: units },
          {
            key: "price",
            title: "Price",
            width: 100,
            align: "right",
            render: (r) => (r.data.price ? formatPrice(text(r.data.price), text(r.data.price_currency) || "GBP") : ""),
          },
          { key: "msg", title: "Note", width: 260, render: (r) => r.message ?? "" },
        ]}
      />
    </Card>
  );
}

function TransactionRowsCard({ preview }: { preview: ImportPreview }) {
  const instruments = useInstruments();
  const [filter, setFilter] = useState<ImportRowStatus | "all">("all");
  const rows = preview.rows.filter((r) => filter === "all" || r.status === filter);
  // With several files, rows are in date order across them; each says which file it's from.
  const several = preview.batch.files.length > 1;
  const fileNames = fileLabels(preview.batch.files);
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
            ...(["new", "duplicate", "unmapped", "error", "held", "ignored"] as const)
              .filter((s) => (s !== "ignored" && s !== "held") || rowCount(preview.batch, s) > 0)
              .map((s) => ({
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
          minWidth={several ? 1000 : 860}
          empty="No rows."
          columns={[
            ...(several
              ? [{ key: "file", title: "File", width: 140, render: (r: ImportRow) => fileNames.get(r.file_id) ?? "" }]
              : []),
            { key: "n", title: "#", width: 50, render: (r) => String(r.file_row) },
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
