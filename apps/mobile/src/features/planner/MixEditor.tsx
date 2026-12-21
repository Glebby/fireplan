import type { AllocationIn, AssetClass } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { Button, Notice, Select, TextField } from "@/components";
import { ASSET_CLASS_LABELS, options } from "@/lib/labels";
import { fractionToPercent, percentToFraction, percentsTotal100 } from "@/lib/money";

interface Row {
  assetClass: AssetClass | "";
  percent: string;
}

const toRows = (mix: AllocationIn[]): Row[] =>
  mix.map((a) => ({ assetClass: a.asset_class, percent: fractionToPercent(a.weight) }));
const key = (mix: AllocationIn[]) => mix.map((a) => `${a.asset_class}:${a.weight}`).join(",");

/** Why `rows` isn't a valid mix, or null if it is. */
function mixError(rows: Row[]): string | null {
  if (rows.length === 0) return "Add at least one asset class.";
  if (rows.some((r) => !r.assetClass || percentToFraction(r.percent) === null)) {
    return "Choose an asset class and percentage for each row.";
  }
  if (new Set(rows.map((r) => r.assetClass)).size !== rows.length) return "Use each asset class once.";
  if (!percentsTotal100(rows.map((r) => r.percent.trim()))) return "Percentages must add up to 100.";
  return null;
}

export interface MixEditorProps {
  label: string;
  hint?: string;
  value: AllocationIn[];
  /** Called only with valid mixes (classes once each, adding up to 100 %). */
  onValid: (mix: AllocationIn[]) => void;
}

/**
 * Asset-class mix editor for plan settings. It keeps rows the user is still editing and reports
 * only complete mixes, so a half-typed row never triggers a solve.
 */
export function MixEditor({ label, hint, value, onValid }: MixEditorProps) {
  const [rows, setRows] = useState<Row[]>(() => toRows(value));
  const [synced, setSynced] = useState(key(value));
  if (synced !== key(value)) {
    // Changed from outside (e.g. discarding edits): show it.
    setSynced(key(value));
    setRows(toRows(value));
  }
  const error = mixError(rows);

  const update = (next: Row[]) => {
    setRows(next);
    if (mixError(next) !== null) return;
    const mix = next.map((r) => ({
      asset_class: r.assetClass as AssetClass,
      weight: percentToFraction(r.percent) ?? "0",
    }));
    if (key(mix) !== key(value)) {
      setSynced(key(mix));
      onValid(mix);
    }
  };

  return (
    <View className="gap-2">
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      {hint ? <Text className="text-sm text-slate-600">{hint}</Text> : null}
      {rows.map((row, index) => (
        <View key={index} className="flex-row items-end gap-2">
          <Select
            label={`Class ${index + 1}`}
            value={row.assetClass}
            options={options(ASSET_CLASS_LABELS)}
            onChange={(assetClass) => update(rows.map((r, i) => (i === index ? { ...r, assetClass } : r)))}
            className="flex-1"
          />
          <TextField
            label="%"
            value={row.percent}
            onChangeText={(percent) => update(rows.map((r, i) => (i === index ? { ...r, percent } : r)))}
            inputMode="decimal"
            className="w-24"
          />
          {rows.length > 1 ? (
            <Button
              title="Remove"
              variant="ghost"
              size="sm"
              onPress={() => update(rows.filter((_, i) => i !== index))}
            />
          ) : null}
        </View>
      ))}
      <Button
        title="Add asset class"
        variant="secondary"
        size="sm"
        className="self-start"
        onPress={() => update([...rows, { assetClass: "", percent: "" }])}
      />
      {error ? <Notice tone="error" message={`${error} The last complete mix is used until then.`} /> : null}
    </View>
  );
}
