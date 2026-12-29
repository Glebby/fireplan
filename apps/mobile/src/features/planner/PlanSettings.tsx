import type {
  GlidePathIn,
  MarketPreset,
  MarketPresetInfo,
  Person,
  ScenarioParams,
  SpendingIn,
  TaxFreeCash,
} from "@fireplan/api-client";
import { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { Card, Checkbox, SegmentedControl, Select, TextField } from "@/components";
import { ASSET_CLASS_LABELS } from "@/lib/labels";
import { fractionToPercent, parseDecimalInput, percentToFraction, roundDecimal } from "@/lib/money";
import { PRESET_DESCRIPTIONS, PRESET_LABELS, TAX_FREE_CASH_LABELS } from "@/lib/planner";

import { usePresets } from "@/api/planner";

import { MixEditor } from "./MixEditor";

function PresetDetails({ preset, presets }: { preset: MarketPreset; presets: MarketPresetInfo[] }) {
  const [open, setOpen] = useState(false);
  const data = presets.find((p) => p.name === preset);
  if (!data) return null;
  return (
    <View>
      <Pressable onPress={() => setOpen(!open)}>
        <Text className="text-sm font-medium text-brand-700">
          {open ? "Hide return assumptions ▲" : "Show return assumptions ▼"}
        </Text>
      </Pressable>
      {open ? (
        <View className="mt-2 gap-1">
          <View className="flex-row gap-3">
            <Text className="flex-1 text-xs font-semibold text-slate-500">Asset class</Text>
            <Text className="w-16 text-right text-xs font-semibold text-slate-500">Return</Text>
            <Text className="w-16 text-right text-xs font-semibold text-slate-500">Volatility</Text>
          </View>
          {data.asset_classes.map((a) => (
            <View key={a.asset_class} className="flex-row gap-3">
              <Text className="flex-1 text-xs text-slate-700">
                {ASSET_CLASS_LABELS[a.asset_class as keyof typeof ASSET_CLASS_LABELS] ?? a.asset_class}
              </Text>
              <Text className="w-16 text-right text-xs text-slate-700">
                {roundDecimal((Number(a.geometric) * 100).toFixed(2), 1)}%
              </Text>
              <Text className="w-16 text-right text-xs text-slate-700">
                {roundDecimal((Number(a.volatility) * 100).toFixed(1), 0)}%
              </Text>
            </View>
          ))}
          <Text className="mt-1 text-xs text-slate-500">
            Real (above inflation) geometric returns per year. All presets share the same volatility and correlations.
          </Text>
        </View>
      ) : null}
    </View>
  );
}

/**
 * A text field that keeps what the user typed and reports only valid values (`parse` returns
 * null for invalid input). It resyncs when the value changes from outside (e.g. discarding edits).
 */
function ValueField({
  label,
  value,
  parse,
  onValid,
  hint,
  invalid,
  className,
}: {
  label: string;
  value: string;
  parse: (text: string) => string | null;
  onValid: (value: string) => void;
  hint?: string;
  invalid: string;
  className?: string;
}) {
  const [text, setText] = useState(value);
  const [error, setError] = useState<string | null>(null);
  const [synced, setSynced] = useState(value);
  if (synced !== value) {
    // The value changed from outside (or was normalised): show it.
    setSynced(value);
    setText(value);
    setError(null);
  }
  return (
    <TextField
      label={label}
      value={text}
      keyboardType="numbers-and-punctuation"
      onChangeText={(next) => {
        setText(next);
        const parsed = parse(next);
        if (parsed === null) {
          setError(invalid);
        } else {
          setError(null);
          if (parsed !== value) onValid(parsed);
        }
      }}
      error={error}
      hint={hint}
      className={className ?? "min-w-[160px] flex-1"}
    />
  );
}

const pounds = (text: string) => parseDecimalInput(text, 2);
const percentIn = (lo: number, hi: number) => (text: string) => {
  const f = percentToFraction(text);
  if (f === null) return null;
  const n = Number(f); // range check only
  return n >= lo && n <= hi ? f : null;
};
const wholeIn = (lo: number, hi: number) => (text: string) =>
  /^\d{1,3}$/.test(text.trim()) && Number(text) >= lo && Number(text) <= hi ? String(Number(text)) : null;

const DEFAULT_GLIDE_PATH: GlidePathIn = {
  target: [
    { asset_class: "global_equity", weight: "0.4" },
    { asset_class: "global_bonds", weight: "0.6" },
  ],
  start_years_from_retirement: -10,
  end_years_from_retirement: 0,
};

function GlidePathFields({ glide, onChange }: { glide: GlidePathIn; onChange: (glide: GlidePathIn) => void }) {
  const start = glide.start_years_from_retirement ?? -10;
  const end = glide.end_years_from_retirement ?? 0;
  return (
    <View className="gap-3 rounded-lg border border-slate-200 p-3">
      <View className="flex-row flex-wrap gap-3">
        <ValueField
          label="Start (years before retiring)"
          value={String(Math.max(0, -start))}
          parse={wholeIn(0, 40)}
          invalid="From 0 to 40."
          onValid={(v) => onChange({ ...glide, start_years_from_retirement: -Number(v) })}
        />
        <ValueField
          label="Finish (years after retiring)"
          value={String(Math.max(0, end))}
          parse={wholeIn(0, 40)}
          invalid="From 0 to 40."
          onValid={(v) => onChange({ ...glide, end_years_from_retirement: Number(v) })}
          hint="0 = reach the target mix at retirement."
        />
      </View>
      <MixEditor
        label="Target mix"
        value={glide.target}
        onValid={(target) => onChange({ ...glide, target })}
      />
    </View>
  );
}

export interface PlanSettingsProps {
  params: ScenarioParams;
  people: Person[];
  onChange: (params: ScenarioParams) => void;
}

export function PlanSettings({ params, people, onChange }: PlanSettingsProps) {
  const { data: presets } = usePresets();
  const set = (patch: Partial<ScenarioParams>) => onChange({ ...params, ...patch });
  const spending: SpendingIn = params.spending ?? {
    mode: "phases",
    decline_rate: "0",
    essential_monthly: "0",
    survivor_ratio: "0.7",
  };
  const setSpending = (patch: Partial<SpendingIn>) => set({ spending: { ...spending, ...patch } });
  const phases = spending.phases ?? [
    { from_age_years: 0, ratio: "1" },
    { from_age_years: 75, ratio: "0.8" },
    { from_age_years: 85, ratio: "0.7" },
  ];
  const setPhase = (index: number, patch: { from_age_years?: number; ratio?: string }) =>
    setSpending({ phases: phases.map((p, i) => (i === index ? { ...p, ...patch } : p)) });
  const primary = people.find((p) => p.is_primary) ?? people[0];
  const partner = people.find((p) => p.id !== primary?.id);

  return (
    <Card
      title="Plan settings"
      description="Assumptions behind every answer. Amounts are in today's money; spending is what you spend after tax."
    >
      <View className="gap-5">
        <View className="gap-3">
          <SegmentedControl<MarketPreset>
            label="Market returns"
            value={params.market_preset}
            onChange={(market_preset) => set({ market_preset })}
            options={(["cautious", "average", "optimistic"] as const).map((value) => ({
              value,
              label: PRESET_LABELS[value],
            }))}
          />
          <Text className="text-sm text-slate-600">{PRESET_DESCRIPTIONS[params.market_preset]}</Text>
          {presets ? <PresetDetails preset={params.market_preset} presets={presets} /> : null}
          <View className="flex-row flex-wrap gap-3">
            <ValueField
              label="Success target (%)"
              value={fractionToPercent(params.success_target)}
              parse={percentIn(0.5, 0.99)}
              invalid="Between 50 and 99."
              onValid={(v) => set({ success_target: v })}
              hint="Share of simulated markets in which the money lasts."
            />
            <ValueField
              label="Plan to age"
              value={String(params.horizon_age_years)}
              parse={wholeIn(70, 110)}
              invalid="Between 70 and 110."
              onValid={(v) => set({ horizon_age_years: Number(v) })}
              hint="Of the younger person."
            />
            <ValueField
              label="Leave at least (£)"
              value={params.legacy_floor}
              parse={pounds}
              invalid="Enter an amount in pounds."
              onValid={(v) => set({ legacy_floor: v })}
              hint="Liquid money left at the end, in today's money."
            />
            <ValueField
              label="Annual fees (%)"
              value={fractionToPercent(params.fee_rate)}
              parse={percentIn(0, 0.03)}
              invalid="Between 0 and 3."
              onValid={(v) => set({ fee_rate: v })}
              hint="Platform fee plus fund charges, on every pot except cash."
            />
            <ValueField
              label="Latest retirement age"
              value={String(params.max_retirement_age_years)}
              parse={wholeIn(40, 90)}
              invalid="Between 40 and 90."
              onValid={(v) => set({ max_retirement_age_years: Number(v) })}
            />
          </View>
        </View>

        <View className="gap-3">
          <Text className="text-base font-semibold text-slate-900">Spending in retirement</Text>
          <SegmentedControl
            value={spending.mode ?? "phases"}
            onChange={(mode) => setSpending({ mode })}
            options={[
              { value: "phases", label: "Go-go / slow-go / no-go" },
              { value: "decline", label: "Gradual decline" },
            ]}
          />
          {(spending.mode ?? "phases") === "phases" ? (
            <View className="gap-2">
              <Text className="text-sm text-slate-600">
                Spending falls in later life. From each age, spend this share of the headline amount.
              </Text>
              {phases.slice(1).map((phase, i) => (
                <View key={i} className="flex-row flex-wrap gap-3">
                  <ValueField
                    label={i === 0 ? "Slow-go from age" : "No-go from age"}
                    value={String(phase.from_age_years)}
                    parse={wholeIn(50, 110)}
                    invalid="An age from 50 to 110."
                    onValid={(v) => setPhase(i + 1, { from_age_years: Number(v) })}
                  />
                  <ValueField
                    label="Share of spending (%)"
                    value={fractionToPercent(phase.ratio)}
                    parse={percentIn(0, 3)}
                    invalid="A percentage, e.g. 80."
                    onValid={(v) => setPhase(i + 1, { ratio: v })}
                  />
                </View>
              ))}
            </View>
          ) : (
            <ValueField
              label="Real decline per year (%)"
              value={fractionToPercent(spending.decline_rate ?? "0")}
              parse={percentIn(0, 0.2)}
              invalid="Between 0 and 20."
              onValid={(v) => setSpending({ decline_rate: v })}
              hint="e.g. 1 = spending falls 1% a year after retirement, in today's money."
            />
          )}
          <View className="flex-row flex-wrap gap-3">
            <ValueField
              label="Essential spending (£/month)"
              value={spending.essential_monthly ?? "0"}
              parse={pounds}
              invalid="Enter an amount in pounds."
              onValid={(v) => setSpending({ essential_monthly: v })}
              hint="Shows how often at least the essentials are covered."
            />
          </View>
        </View>

        <View className="gap-3">
          <Text className="text-base font-semibold text-slate-900">Investments</Text>
          <Checkbox
            label="Move to a safer mix around retirement (glide path)"
            hint="Every pot except cash shifts gradually, year by year, from its own mix to the target mix."
            checked={params.glide_path != null}
            onChange={(on) => set({ glide_path: on ? DEFAULT_GLIDE_PATH : null })}
          />
          {params.glide_path ? <GlidePathFields glide={params.glide_path} onChange={(glide_path) => set({ glide_path })} /> : null}
          <MixEditor
            label="Mix assumed for accounts without holdings"
            hint="Used for accounts that only record a value, such as most workplace pensions."
            value={params.unpriced_allocation ?? []}
            onValid={(unpriced_allocation) => set({ unpriced_allocation })}
          />
        </View>

        <View className="gap-3">
          <Text className="text-base font-semibold text-slate-900">Pensions</Text>
          <SegmentedControl<TaxFreeCash>
            label="Tax-free cash"
            value={params.tax_free_cash}
            onChange={(tax_free_cash) => set({ tax_free_cash })}
            options={(["ufpls", "upfront"] as const).map((value) => ({ value, label: TAX_FREE_CASH_LABELS[value] }))}
          />
        </View>

        {partner && primary ? (
          <View className="gap-3">
            <Text className="text-base font-semibold text-slate-900">{partner.name}</Text>
            <Checkbox
              label={`${partner.name} retires in the same month as ${primary.name}`}
              checked={params.linked_retirement}
              onChange={(linked_retirement) => set({ linked_retirement })}
            />
            {!params.linked_retirement ? (
              <ValueField
                label={`${partner.name}'s retirement age (blank = already retired)`}
                value={
                  params.partner_retirement_age_months == null
                    ? ""
                    : String(Math.round(params.partner_retirement_age_months / 12))
                }
                parse={(t) => (t.trim() === "" ? "" : wholeIn(30, 90)(t))}
                invalid="An age from 30 to 90, or blank."
                onValid={(v) => set({ partner_retirement_age_months: v === "" ? null : Number(v) * 12 })}
                hint="Ends salary streams that end at their retirement."
              />
            ) : null}
            <Checkbox
              label="Survivor scenario"
              hint="One person dies at a set age: their pots pass to the other, spending drops and survivor pensions continue."
              checked={params.survivor != null}
              onChange={(on) =>
                set({ survivor: on ? { person_id: primary.id, death_age_years: 80 } : null })
              }
            />
            {params.survivor ? (
              <View className="flex-row flex-wrap gap-3">
                <Select<string>
                  label="Who dies first"
                  value={params.survivor.person_id}
                  options={people.map((p) => ({ value: p.id, label: p.name }))}
                  onChange={(person_id) =>
                    set({ survivor: { person_id, death_age_years: params.survivor?.death_age_years ?? 80 } })
                  }
                  className="min-w-[160px] flex-1"
                />
                <ValueField
                  label="At age"
                  value={String(params.survivor.death_age_years)}
                  parse={wholeIn(40, 110)}
                  invalid="An age from 40 to 110."
                  onValid={(v) =>
                    set({
                      survivor: {
                        person_id: params.survivor?.person_id ?? primary.id,
                        death_age_years: Number(v),
                      },
                    })
                  }
                />
                <ValueField
                  label="Survivor's spending (%)"
                  value={fractionToPercent(spending.survivor_ratio ?? "0.7")}
                  parse={percentIn(0, 1.5)}
                  invalid="A percentage, e.g. 70."
                  onValid={(v) => setSpending({ survivor_ratio: v })}
                />
              </View>
            ) : null}
          </View>
        ) : null}
      </View>
    </Card>
  );
}
