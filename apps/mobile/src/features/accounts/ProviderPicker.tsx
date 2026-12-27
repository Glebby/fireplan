import type { Provider, ProviderCreate } from "@fireplan/api-client";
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
  // True while `resolve` runs (creating, or recovering from a conflict), so the form keeps its
  // actions disabled until it knows which provider it saves.
  const [resolving, setResolving] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);

  const ready = providers.isSuccess && builtins.isSuccess;
  const error = value === CUSTOM && !customName.trim() ? "Enter the provider's name." : null;

  /** A provider of the household with that name, which must have the wanted integration when one
   * is asked for (a built-in): never silently link an account to a provider without it. */
  const reusable = (list: Provider[] | undefined, body: ProviderCreate): string | null => {
    const found = list?.find((p) => sameName(p.name, body.name));
    if (!found) return null;
    if (body.integration !== "none" && found.integration !== body.integration) {
      const message =
        `You already have a provider called ${found.name} without the ${body.name} ` +
        "integration. Choose it from the list, or set its integration in Settings > Providers.";
      setConflict(message);
      throw new Error(message);
    }
    return found.id;
  };

  /** Creates the provider. If someone else added that name meanwhile (409), uses theirs. */
  const createOrReuse = async (body: ProviderCreate): Promise<string> => {
    try {
      return (await create.mutateAsync(body)).id;
    } catch (failure) {
      const found = reusable((await providers.refetch()).data, body);
      if (!found) throw failure;
      create.reset();
      return found;
    }
  };

  const obtain = async (body: ProviderCreate) => reusable(providers.data, body) ?? (await createOrReuse(body));

  /** The chosen provider's id, creating it first if needed. The picker then shows that provider,
   * so a retry after a failed save submits what's displayed. */
  const resolve = async (): Promise<string | null> => {
    if (!value) return null;
    setResolving(true);
    setConflict(null);
    try {
      let id: string | null = value;
      if (value === CUSTOM) {
        id = await obtain({ name: customName.trim(), integration: "none" });
      } else if (value.startsWith(BUILTIN_PREFIX)) {
        const builtin = builtins.data?.find((b) => `${BUILTIN_PREFIX}${b.integration}` === value);
        id = builtin ? await obtain(builtin) : null;
      }
      setValue(id ?? "");
      setCustomName("");
      return id;
    } finally {
      setResolving(false);
    }
  };

  /** The chosen provider's broker integration ("none" for custom providers or none chosen). */
  const integration = value.startsWith(BUILTIN_PREFIX)
    ? value.slice(BUILTIN_PREFIX.length)
    : (providers.data?.find((p) => p.id === value)?.integration ?? "none");

  return {
    value,
    setValue,
    customName,
    setCustomName,
    providers,
    builtins,
    create,
    ready,
    error,
    resolve,
    resolving,
    conflict,
    integration,
  };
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
        {choice.conflict ? (
          <Notice tone="error" message={choice.conflict} />
        ) : choice.create.error ? (
          <Notice tone="error" message={choice.create.error.message} />
        ) : null}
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
