import type { Account, Person } from "@fireplan/api-client";
import { Pressable, Text, View } from "react-native";

import { Button, Card } from "@/components";
import { cn } from "@/lib/cn";
import { WRAPPER_LABELS, WRAPPER_ORDER } from "@/lib/labels";

import {
  isEmptySelection,
  JOINT,
  NO_PROVIDER,
  ownerKey,
  providerKey,
  selectedAccounts,
  toggle,
  EMPTY_SELECTION,
  type Grouping,
  type Selection,
} from "./selection";

interface Choice {
  value: string;
  label: string;
}

function Chip({ label, pressed, onPress }: { label: string; pressed: boolean; onPress: () => void }) {
  return (
    <Pressable
      role="button"
      aria-pressed={pressed}
      onPress={onPress}
      className={cn(
        "rounded-full border px-3 py-1",
        pressed ? "border-brand-700 bg-brand-700" : "border-slate-300 bg-white web:hover:bg-slate-100",
      )}
    >
      <Text className={cn("text-sm", pressed ? "font-medium text-white" : "text-slate-700")}>{label}</Text>
    </Pressable>
  );
}

function ChoiceRow({
  title,
  grouping,
  choices,
  selection,
  onChange,
}: {
  title: string;
  grouping: Grouping;
  choices: Choice[];
  selection: Selection;
  onChange: (next: Selection) => void;
}) {
  const chosen = selection[grouping] as string[];
  return (
    <View accessibilityRole="toolbar" aria-label={title} className="gap-1.5">
      <Text className="text-xs font-medium uppercase tracking-wide text-slate-500">{title}</Text>
      <View className="flex-row flex-wrap gap-2">
        {choices.map((c) => (
          <Chip
            key={c.value}
            label={c.label}
            pressed={chosen.includes(c.value)}
            onPress={() => onChange(toggle(selection, grouping, c.value as never))}
          />
        ))}
      </View>
    </View>
  );
}

function unique<T>(items: T[], key: (item: T) => string): T[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const k = key(item);
    if (seen.has(k)) return false;
    seen.add(k);
    return true;
  });
}

/** Groupings with fewer than two choices are hidden: they can't narrow anything down. */
export function SelectionCard({
  accounts,
  people,
  selection,
  onChange,
}: {
  accounts: Account[];
  people: Person[] | undefined;
  selection: Selection;
  onChange: (next: Selection) => void;
}) {
  const names = new Map((people ?? []).map((p) => [p.id, p.name]));
  const owners: Choice[] = unique(accounts.map(ownerKey), (k) => k)
    .map((k) => ({ value: k, label: k === JOINT ? "Joint" : (names.get(k) ?? "Unknown") }))
    .sort((a, b) => (a.value === JOINT ? 1 : b.value === JOINT ? -1 : a.label.localeCompare(b.label)));
  const wrappers: Choice[] = WRAPPER_ORDER.filter((w) => accounts.some((a) => a.wrapper === w)).map((w) => ({
    value: w,
    label: WRAPPER_LABELS[w],
  }));
  const providers: Choice[] = unique(accounts, providerKey)
    .map((a) => ({ value: providerKey(a), label: a.provider?.name ?? "No provider" }))
    .sort((a, b) =>
      a.value === NO_PROVIDER ? 1 : b.value === NO_PROVIDER ? -1 : a.label.localeCompare(b.label),
    );
  const tags: Choice[] = unique(
    accounts.flatMap((a) => a.tags),
    (t) => t.id,
  )
    .map((t) => ({ value: t.id, label: t.name }))
    .sort((a, b) => a.label.localeCompare(b.label));
  const accountChoices: Choice[] = [...accounts]
    .sort((a, b) => a.name.localeCompare(b.name))
    .map((a) => ({ value: a.id, label: a.name }));

  const count = selectedAccounts(accounts, selection).length;
  const rows: { title: string; grouping: Grouping; choices: Choice[] }[] = [
    { title: "Owner", grouping: "owners", choices: owners },
    { title: "Wrapper", grouping: "wrappers", choices: wrappers },
    { title: "Provider", grouping: "providers", choices: providers },
    { title: "Tags", grouping: "tags", choices: tags },
    { title: "Accounts", grouping: "accounts", choices: accountChoices },
  ];

  return (
    <Card
      title="Selection"
      description={
        isEmptySelection(selection)
          ? `All ${accounts.length} accounts. Pick owners, wrappers, providers, tags or accounts to narrow the charts and returns.`
          : `${count} of ${accounts.length} accounts match.`
      }
      action={
        isEmptySelection(selection) ? null : (
          <Button title="Clear" size="sm" variant="secondary" onPress={() => onChange(EMPTY_SELECTION)} />
        )
      }
    >
      <View className="gap-3">
        {rows
          .filter((r) => r.choices.length > 1 || (selection[r.grouping] as string[]).length > 0)
          .map((r) => (
            <ChoiceRow key={r.grouping} {...r} selection={selection} onChange={onChange} />
          ))}
      </View>
    </Card>
  );
}
