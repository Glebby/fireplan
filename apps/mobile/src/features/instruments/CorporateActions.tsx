import type { Instrument } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useApplySplit, useConvertInstrument, useMergeInstrument, useMergePreview } from "@/api/portfolio";
import { Button, Card, DateField, Notice, Select, TextField } from "@/components";
import { todayIso } from "@/lib/dates";

type Action = "split" | "merge" | "convert" | null;

function instrumentOptions(instruments: Instrument[], exclude?: string) {
  return instruments
    .filter((i) => i.id !== exclude)
    .map((i) => ({ value: i.id, label: `${i.name} (${i.currency})` }));
}

function SplitForm({ instruments, onDone }: { instruments: Instrument[]; onDone: () => void }) {
  const apply = useApplySplit();
  const [instrumentId, setInstrumentId] = useState("");
  const [date, setDate] = useState(todayIso());
  const [ratioTo, setRatioTo] = useState("2");
  const [ratioFrom, setRatioFrom] = useState("1");

  const parsedTo = parseInt(ratioTo, 10);
  const parsedFrom = parseInt(ratioFrom, 10);
  const ratioValid = parsedTo >= 1 && parsedFrom >= 1 && parsedTo !== parsedFrom;

  const submit = () => {
    if (!instrumentId || !ratioValid) return;
    apply.mutate(
      {
        instrument_id: instrumentId,
        effective_date: date,
        ratio_to: parsedTo,
        ratio_from: parsedFrom,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <View className="gap-3">
      <Text className="text-sm font-medium">Apply a stock split or consolidation to all accounts.</Text>
      <Select label="Instrument" options={instrumentOptions(instruments)} value={instrumentId} onChange={setInstrumentId} />
      <DateField label="Effective date" value={date} onChange={setDate} />
      <View className="flex-row gap-3">
        <TextField label="New shares" value={ratioTo} onChangeText={setRatioTo} className="flex-1" keyboardType="number-pad" />
        <TextField label="Per old shares" value={ratioFrom} onChangeText={setRatioFrom} className="flex-1" keyboardType="number-pad" />
      </View>
      <Text className="text-xs text-slate-500">
        A 10:1 split gives 10 new shares per 1 old. A 1:5 consolidation gives 1 new per 5 old.
      </Text>
      {apply.error ? <Notice tone="error" message={apply.error.message} /> : null}
      <View className="flex-row justify-end gap-2">
        <Button title="Cancel" variant="secondary" onPress={onDone} />
        <Button title="Apply split" loading={apply.isPending} disabled={!instrumentId || !ratioValid} onPress={submit} />
      </View>
    </View>
  );
}

function MergeForm({ instruments, onDone }: { instruments: Instrument[]; onDone: () => void }) {
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const preview = useMergePreview(sourceId, targetId);
  const merge = useMergeInstrument(sourceId);

  const submit = () => {
    if (!sourceId || !targetId) return;
    merge.mutate({ target_instrument_id: targetId }, { onSuccess: onDone });
  };

  return (
    <View className="gap-3">
      <Text className="text-sm font-medium">
        Merge a duplicate instrument into the real one. All transactions, prices and symbols are moved.
      </Text>
      <Select label="Duplicate (will be deleted)" options={instrumentOptions(instruments, targetId)} value={sourceId} onChange={setSourceId} />
      <Select label="Merge into (kept)" options={instrumentOptions(instruments, sourceId)} value={targetId} onChange={setTargetId} />
      {preview.data ? (
        <View className="rounded-md bg-slate-100 p-3">
          <Text className="text-sm text-slate-700">
            {preview.data.transactions} transaction{preview.data.transactions !== 1 ? "s" : ""},{" "}
            {preview.data.prices} price{preview.data.prices !== 1 ? "s" : ""},{" "}
            {preview.data.symbols} symbol{preview.data.symbols !== 1 ? "s" : ""} will be moved.
          </Text>
        </View>
      ) : null}
      {merge.error ? <Notice tone="error" message={merge.error.message} /> : null}
      <View className="flex-row justify-end gap-2">
        <Button title="Cancel" variant="secondary" onPress={onDone} />
        <Button
          title="Merge"
          loading={merge.isPending}
          disabled={!sourceId || !targetId || sourceId === targetId}
          onPress={submit}
        />
      </View>
    </View>
  );
}

function ConvertForm({ instruments, onDone }: { instruments: Instrument[]; onDone: () => void }) {
  const convert = useConvertInstrument();
  const [sourceId, setSourceId] = useState("");
  const [targetId, setTargetId] = useState("");
  const [date, setDate] = useState(todayIso());
  const [ratioTo, setRatioTo] = useState("1");
  const [ratioFrom, setRatioFrom] = useState("1");

  const parsedTo = parseInt(ratioTo, 10);
  const parsedFrom = parseInt(ratioFrom, 10);
  const ratioValid = parsedTo >= 1 && parsedFrom >= 1;

  const submit = () => {
    if (!sourceId || !targetId || !ratioValid) return;
    convert.mutate(
      {
        source_instrument_id: sourceId,
        target_instrument_id: targetId,
        effective_date: date,
        ratio_to: parsedTo,
        ratio_from: parsedFrom,
      },
      { onSuccess: onDone },
    );
  };

  return (
    <View className="gap-3">
      <Text className="text-sm font-medium">
        Convert all holdings of one instrument into another (e.g. fund re-registration). Book cost transfers across.
      </Text>
      <Select label="From instrument" options={instrumentOptions(instruments, targetId)} value={sourceId} onChange={setSourceId} />
      <Select label="To instrument" options={instrumentOptions(instruments, sourceId)} value={targetId} onChange={setTargetId} />
      <DateField label="Effective date" value={date} onChange={setDate} />
      <View className="flex-row gap-3">
        <TextField label="New units" value={ratioTo} onChangeText={setRatioTo} className="flex-1" keyboardType="number-pad" />
        <TextField label="Per old units" value={ratioFrom} onChangeText={setRatioFrom} className="flex-1" keyboardType="number-pad" />
      </View>
      <Text className="text-xs text-slate-500">Use 1:1 if the number of units stays the same.</Text>
      {convert.error ? <Notice tone="error" message={convert.error.message} /> : null}
      <View className="flex-row justify-end gap-2">
        <Button title="Cancel" variant="secondary" onPress={onDone} />
        <Button
          title="Convert"
          loading={convert.isPending}
          disabled={!sourceId || !targetId || sourceId === targetId || !ratioValid}
          onPress={submit}
        />
      </View>
    </View>
  );
}

export function CorporateActionsCard({ instruments }: { instruments: Instrument[] }) {
  const [action, setAction] = useState<Action>(null);
  const close = () => setAction(null);

  if (instruments.length === 0) return null;

  return (
    <Card title="Corporate actions" description="Stock splits, instrument merges and conversions.">
      {action === null ? (
        <View className="flex-row flex-wrap gap-2">
          <Button title="Apply split" variant="secondary" onPress={() => setAction("split")} />
          <Button title="Merge duplicates" variant="secondary" onPress={() => setAction("merge")} />
          <Button title="Convert instrument" variant="secondary" onPress={() => setAction("convert")} />
        </View>
      ) : (
        <View className="rounded-lg border border-slate-200 bg-slate-50 p-4">
          {action === "split" ? (
            <SplitForm instruments={instruments} onDone={close} />
          ) : action === "merge" ? (
            <MergeForm instruments={instruments} onDone={close} />
          ) : (
            <ConvertForm instruments={instruments} onDone={close} />
          )}
        </View>
      )}
    </Card>
  );
}
