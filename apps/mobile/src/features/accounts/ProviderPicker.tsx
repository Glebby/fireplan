import type { ProviderCreate } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useAccountProviders, useBuiltinProviders, useCreateProvider } from "@/api/portfolio";
import { ErrorState, Notice, Select, TextField } from "@/components";

const CUSTOM = "custom";
const BUILTIN_PREFIX = "builtin:";

const sameName = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/** The account form's provider choice: a household provider, a built-in broker the household
 * hasn't added yet, or a new custom name. The last two are created on save (`resolve`). */
export function useProviderChoice(initialId: string) {
  const providers = useAccountProviders();
  const builtins = useBuiltinProviders();
  const create = useCreateProvider();
  const [value, setValue] = useState(initialId);
  const [customName, setCustomName] = useState("");

  const ready = providers.isSuccess && builtins.isSuccess;
  const error = value === CUSTOM && !customName.trim() ? "Enter the provider's name." : null;

  /** Creates the provider. If someone else added that name meanwhile (409), uses theirs. */
  const createOrReuse = async (body: ProviderCreate): Promise<string> => {
    try {
      return (await create.mutateAsync(body)).id;
    } catch (failure) {
      const fresh = (await providers.refetch()).data ?? [];
      const found = fresh.find((p) => sameName(p.name, body.name));
      if (!found) throw failure;
      create.reset();
      return found.id;
    }
  };

  /** The chosen provider's id, creating it first if needed. The picker then shows that provider,
   * so a retry after a failed save submits what's displayed. */
  const resolve = async (): Promise<string | null> => {
    if (!value) return null;
    const existing = (wanted: string) => providers.data?.find((p) => sameName(p.name, wanted))?.id;
    let id: string | null = value;
    if (value === CUSTOM) {
      const wanted = customName.trim();
      id = existing(wanted) ?? (await createOrReuse({ name: wanted, integration: "none" }));
    } else if (value.startsWith(BUILTIN_PREFIX)) {
      const builtin = builtins.data?.find((b) => `${BUILTIN_PREFIX}${b.integration}` === value);
      id = builtin ? (existing(builtin.name) ?? (await createOrReuse(builtin))) : null;
    }
    setValue(id ?? "");
    setCustomName("");
    return id;
  };

  return { value, setValue, customName, setCustomName, providers, builtins, create, ready, error, resolve };
}

export type ProviderChoice = ReturnType<typeof useProviderChoice>;

export function ProviderPicker({ choice, submitted }: { choice: ProviderChoice; submitted: boolean }) {
  const { providers, builtins } = choice;
  const failed = providers.isError ? providers : builtins.isError ? builtins : null;
  if (failed) {
    return (
      <View className="min-w-[200px] flex-1">
        <ErrorState error={failed.error} onRetry={() => void failed.refetch()} />
      </View>
    );
  }

  const household = providers.data ?? [];
  const options = [
    ...household.map((p) => ({ value: p.id, label: p.name })),
    // Built-in brokers the household hasn't added yet (by integration or name).
    ...(builtins.data ?? [])
      .filter((b) => !household.some((p) => p.integration === b.integration || sameName(p.name, b.name)))
      .map((b) => ({ value: `${BUILTIN_PREFIX}${b.integration}`, label: b.name })),
    { value: CUSTOM, label: "Add a custom provider…" },
  ];

  return (
    <>
      <View className="min-w-[200px] flex-1 gap-2">
        <Select
          label="Provider"
          value={choice.ready ? choice.value : ""}
          options={options}
          onChange={choice.setValue}
          allowEmpty
          placeholder={choice.ready ? "No provider" : "Loading providers…"}
          onClear={() => choice.setValue("")}
          disabled={!choice.ready}
          hint="Your broker, platform, bank or pension provider. Manage them in Settings."
        />
        {choice.create.error ? <Notice tone="error" message={choice.create.error.message} /> : null}
      </View>
      {choice.value === CUSTOM ? (
        <TextField
          label="Provider name"
          value={choice.customName}
          onChangeText={choice.setCustomName}
          maxLength={120}
          placeholder="e.g. your pension provider"
          error={submitted ? choice.error : null}
          className="min-w-[200px] flex-1"
        />
      ) : null}
    </>
  );
}
