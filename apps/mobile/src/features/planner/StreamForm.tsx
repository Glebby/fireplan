import type { AnchorIn, AnchorKind, Person, PotWrapper, StreamIn, StreamKind } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { Button, Checkbox, DateField, Notice, SegmentedControl, Select, TextField } from "@/components";
import { options } from "@/lib/labels";
import { fractionToPercent, parseDecimalInput, percentToFraction } from "@/lib/money";
import {
  ANCHOR_KIND_LABELS,
  POT_WRAPPER_LABELS,
  POT_WRAPPER_ORDER,
  STREAM_KIND_LABELS,
  STREAM_KIND_ORDER,
} from "@/lib/planner";

type AnchorChoice = AnchorKind | "none";

interface AnchorState {
  kind: AnchorChoice;
  on: string;
  years: string;
}

function anchorState(anchor: AnchorIn | null | undefined): AnchorState {
  return {
    kind: anchor?.kind ?? "none",
    on: anchor?.on ?? "",
    years: anchor?.kind === "age" ? String(anchor.years ?? "") : "",
  };
}

// 2026/27 full new State Pension: £241.30 a week.
const FULL_STATE_PENSION = "12547.60";

function at(kind: AnchorKind, extra: Partial<AnchorIn> = {}): AnchorIn {
  return { kind, years: 0, months: 0, ...extra };
}

function defaultsFor(kind: StreamKind): Partial<StreamIn> {
  switch (kind) {
    case "employment":
      return { frequency: "monthly", start: null, end: at("retirement") };
    case "contribution":
      return { frequency: "monthly", start: null, end: at("retirement"), target_wrapper: "pension" };
    case "state_pension":
      return { frequency: "annual", amount: FULL_STATE_PENSION, start: at("state_pension_age"), end: null };
    case "db_pension":
      return { frequency: "annual", start: at("age", { years: 65 }), end: null, survivor_fraction: "0.5" };
    case "annuity":
      return { frequency: "annual", start: at("retirement"), end: null };
    case "one_off":
      return { frequency: "once", start: at("age", { years: 60 }), end: null, target_wrapper: "gia" };
    default:
      return { frequency: "monthly", start: null, end: null };
  }
}

const ANCHOR_CHOICES = [
  { value: "none" as const, label: "—" },
  ...options(ANCHOR_KIND_LABELS, ["date", "age", "retirement", "state_pension_age", "pension_access"]),
];

function AnchorField({
  label,
  noneLabel,
  state,
  onChange,
  error,
}: {
  label: string;
  noneLabel: string;
  state: AnchorState;
  onChange: (state: AnchorState) => void;
  error?: string | null;
}) {
  return (
    <View className="gap-2">
      <Select<AnchorChoice>
        label={label}
        value={state.kind}
        options={ANCHOR_CHOICES.map((c) => (c.value === "none" ? { ...c, label: noneLabel } : c))}
        onChange={(kind) => onChange({ ...state, kind })}
      />
      {state.kind === "date" ? (
        <DateField label={`${label}: date`} value={state.on} onChange={(on) => onChange({ ...state, on })} error={error} />
      ) : state.kind === "age" ? (
        <TextField
          label={`${label}: age (years)`}
          value={state.years}
          onChangeText={(years) => onChange({ ...state, years })}
          keyboardType="number-pad"
          error={error}
        />
      ) : null}
    </View>
  );
}

function toAnchor(state: AnchorState, personId: string | null): AnchorIn | null | string {
  switch (state.kind) {
    case "none":
      return null;
    case "date":
      return /^\d{4}-\d{2}-\d{2}$/.test(state.on) ? at("date", { on: state.on }) : "Enter a date.";
    case "age": {
      const years = Number(state.years);
      if (!/^\d{1,3}$/.test(state.years) || years > 120) return "Enter an age in whole years.";
      return at("age", { years, person_id: personId });
    }
    default:
      return at(state.kind, { person_id: personId });
  }
}

export interface StreamFormProps {
  stream?: StreamIn;
  people: Person[];
  onSave: (stream: StreamIn) => void;
  onCancel: () => void;
}

export function StreamForm({ stream, people, onSave, onCancel }: StreamFormProps) {
  const primary = people.find((p) => p.is_primary) ?? people[0];
  // A new stream starts as a salary, with the salary defaults (it ends at retirement).
  const initial: Partial<StreamIn> = stream ?? defaultsFor("employment");
  const [kind, setKind] = useState<StreamKind>(stream?.kind ?? "employment");
  const [name, setName] = useState(stream?.name ?? "");
  const [amount, setAmount] = useState(stream?.amount ?? "");
  const [frequency, setFrequency] = useState<"monthly" | "annual">(
    stream?.frequency === "annual" ? "annual" : "monthly",
  );
  const [personId, setPersonId] = useState(stream?.person_id ?? primary?.id ?? "");
  const [start, setStart] = useState(anchorState(initial.start));
  const [end, setEnd] = useState(anchorState(initial.end));
  const [target, setTarget] = useState<PotWrapper | "">(stream?.target_wrapper ?? "");
  const [taxable, setTaxable] = useState(stream?.taxable ?? true);
  const [growth, setGrowth] = useState(stream ? fractionToPercent(stream.real_growth ?? "0") : "0");
  const [survivor, setSurvivor] = useState(stream ? fractionToPercent(stream.survivor_fraction ?? "0") : "0");
  const [errors, setErrors] = useState<Record<string, string>>({});

  const isOneOff = kind === "one_off";
  const isContribution = kind === "contribution";
  const hasTarget = isContribution || isOneOff;
  const hasSurvivor = kind === "db_pension" || kind === "annuity" || kind === "state_pension";

  const changeKind = (next: StreamKind) => {
    setKind(next);
    if (stream) return;
    const d = defaultsFor(next);
    if (d.amount) setAmount(d.amount);
    setFrequency(d.frequency === "annual" ? "annual" : "monthly");
    setStart(anchorState(d.start));
    setEnd(anchorState(d.end));
    setTarget(d.target_wrapper ?? "");
    setSurvivor(fractionToPercent(d.survivor_fraction ?? "0"));
    if (!name) setName(STREAM_KIND_LABELS[next].split(" (")[0] ?? "");
  };

  const submit = () => {
    const next: Record<string, string> = {};
    const negative = amount.trim().startsWith("-");
    const parsed = parseDecimalInput(negative ? amount.trim().slice(1) : amount, 2);
    const cleaned = parsed === null ? null : negative ? `-${parsed}` : parsed;
    if (!name.trim()) next.name = "Give it a name.";
    if (cleaned === null) next.amount = "Enter an amount in pounds.";
    else if (!isOneOff && cleaned.startsWith("-")) next.amount = "Only one-offs can be negative (an expense).";
    const startAnchor = toAnchor(start, personId || null);
    const endAnchor = isOneOff ? null : toAnchor(end, personId || null);
    if (typeof startAnchor === "string") next.start = startAnchor;
    if (typeof endAnchor === "string") next.end = endAnchor;
    if (isOneOff && start.kind === "none") next.start = "Choose when it happens.";
    if (isContribution && !target) next.target = "Choose the pot it goes into.";
    const growthFraction = percentToFraction(growth || "0");
    if (growthFraction === null) next.growth = "Enter a percentage, e.g. 0 or 1.5.";
    const survivorFraction = percentToFraction(survivor || "0");
    if (survivorFraction === null) next.survivor = "Enter a percentage from 0 to 100.";
    setErrors(next);
    if (Object.keys(next).length || cleaned === null) return;
    onSave({
      id: stream?.id,
      name: name.trim(),
      kind,
      amount: cleaned,
      frequency: isOneOff ? "once" : frequency,
      person_id: personId || null,
      start: typeof startAnchor === "string" ? null : startAnchor,
      end: typeof endAnchor === "string" ? null : endAnchor,
      target_wrapper: hasTarget && target ? target : null,
      taxable: isContribution || isOneOff ? true : taxable,
      real_growth: growthFraction ?? "0",
      survivor_fraction: hasSurvivor ? (survivorFraction ?? "0") : "0",
    });
  };

  return (
    <View className="gap-3">
      <Select<StreamKind> label="Type" value={kind} options={options(STREAM_KIND_LABELS, STREAM_KIND_ORDER)} onChange={changeKind} />
      <TextField label="Name" value={name} onChangeText={setName} error={errors.name} />
      {people.length > 1 ? (
        <Select<string>
          label={isContribution ? "Whose pot" : "Whose income"}
          value={personId}
          options={people.map((p) => ({ value: p.id, label: p.name }))}
          onChange={setPersonId}
        />
      ) : null}
      <View className="flex-row flex-wrap items-end gap-3">
        <TextField
          label={isOneOff ? "Amount (negative for an expense)" : "Amount (today's money)"}
          value={amount}
          onChangeText={setAmount}
          keyboardType="numbers-and-punctuation"
          error={errors.amount}
          hint={kind === "state_pension" ? "Full new State Pension 2026/27. Check your forecast on gov.uk." : undefined}
          className="min-w-[200px] flex-1"
        />
        {!isOneOff ? (
          <SegmentedControl
            value={frequency}
            onChange={setFrequency}
            options={[
              { value: "monthly", label: "Monthly" },
              { value: "annual", label: "Yearly" },
            ]}
          />
        ) : null}
      </View>
      {hasTarget ? (
        <Select<PotWrapper>
          label={isOneOff ? "Goes into (if money comes in)" : "Pays into"}
          value={target}
          options={options(POT_WRAPPER_LABELS, POT_WRAPPER_ORDER)}
          onChange={setTarget}
          error={errors.target}
          hint={isContribution ? "Pension contributions are gross (including tax relief)." : undefined}
        />
      ) : null}
      <AnchorField
        label={isOneOff ? "When" : "Starts"}
        noneLabel="Now"
        state={start}
        onChange={setStart}
        error={errors.start}
      />
      {!isOneOff ? <AnchorField label="Ends" noneLabel="Never" state={end} onChange={setEnd} error={errors.end} /> : null}
      {!isOneOff ? (
        <TextField
          label="Growth above inflation (% a year)"
          value={growth}
          onChangeText={setGrowth}
          keyboardType="numbers-and-punctuation"
          error={errors.growth}
          hint="0 keeps it level in today's money."
        />
      ) : null}
      {hasSurvivor ? (
        <TextField
          label="Continues to a survivor (%)"
          value={survivor}
          onChangeText={setSurvivor}
          keyboardType="decimal-pad"
          error={errors.survivor}
          hint="Used only in the survivor scenario."
        />
      ) : null}
      {!isContribution && !isOneOff ? (
        <Checkbox label="Taxable income" checked={taxable} onChange={setTaxable} />
      ) : null}
      {Object.keys(errors).length ? <Notice tone="error" message="Please fix the highlighted fields." /> : null}
      <View className="flex-row gap-3">
        <Button title={stream ? "Update" : "Add"} onPress={submit} />
        <Button title="Cancel" variant="secondary" onPress={onCancel} />
      </View>
    </View>
  );
}
