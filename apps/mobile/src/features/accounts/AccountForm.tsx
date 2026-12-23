import type { Account, AccountKind, Wrapper } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import {
  useAccountProviders,
  useBuiltinProviders,
  useCreateAccount,
  useCreateProvider,
  useCreateTag,
  useTags,
  useUpdateAccount,
} from "@/api/portfolio";
import { usePeople } from "@/api/queries";
import {
  Button,
  Checkbox,
  Notice,
  SegmentedControl,
  Select,
  TextField,
} from "@/components";
import { useCurrentMe } from "@/features/auth/me-context";
import { ACCOUNT_KIND_LABELS, WRAPPER_LABELS, WRAPPER_ORDER, options } from "@/lib/labels";

const MANUAL_BY_DEFAULT: Wrapper[] = ["workplace_dc", "db_pension", "cash", "property"];
const EXCLUDED_BY_DEFAULT: Wrapper[] = ["property", "db_pension"];
const JOINT = "joint";
const CUSTOM = "custom";
const BUILTIN_PREFIX = "builtin:";

export interface AccountFormProps {
  account?: Account;
  /** The account already has transactions or valuations, so its kind can't change. */
  kindLocked?: boolean;
  onDone: (account?: Account) => void;
}

export function AccountForm({ account, kindLocked = false, onDone }: AccountFormProps) {
  const me = useCurrentMe();
  const people = usePeople();
  const tags = useTags();
  const createTag = useCreateTag();
  const providers = useAccountProviders();
  const builtins = useBuiltinProviders();
  const createProvider = useCreateProvider();
  const create = useCreateAccount();
  const update = useUpdateAccount();
  const mutation = account ? update : create;

  const [name, setName] = useState(account?.name ?? "");
  const [wrapper, setWrapper] = useState<Wrapper | "">(account?.wrapper ?? "");
  const [kind, setKind] = useState<AccountKind>(account?.kind ?? "ledger");
  const [kindTouched, setKindTouched] = useState(Boolean(account));
  const [provider, setProvider] = useState(account?.provider?.id ?? "");
  const [customProvider, setCustomProvider] = useState("");
  const [currency, setCurrency] = useState(account?.currency ?? me.household.base_currency);
  const [owner, setOwner] = useState<string>(account ? (account.owner_person_id ?? JOINT) : "");
  const [tagIds, setTagIds] = useState<string[]>(account?.tags.map((t) => t.id) ?? []);
  const [planner, setPlanner] = useState(account?.include_in_planner ?? true);
  const [plannerTouched, setPlannerTouched] = useState(Boolean(account));
  const [newTag, setNewTag] = useState("");
  const [submitted, setSubmitted] = useState(false);

  const chooseWrapper = (value: Wrapper) => {
    setWrapper(value);
    if (!kindTouched) setKind(MANUAL_BY_DEFAULT.includes(value) ? "manual" : "ledger");
    if (!plannerTouched) setPlanner(!EXCLUDED_BY_DEFAULT.includes(value));
  };

  const errors = {
    name: !name.trim() ? "Enter a name." : null,
    wrapper: !wrapper ? "Choose the account type." : null,
    currency: /^[A-Z]{3}$/.test(currency.trim().toUpperCase()) ? null : "Use a 3-letter code, e.g. GBP.",
    owner: !owner ? "Choose who owns it." : null,
    provider: provider === CUSTOM && !customProvider.trim() ? "Enter the provider's name." : null,
  };
  const valid = !Object.values(errors).some(Boolean);

  /** The chosen provider's id, creating the household's provider first for a built-in broker
   * or a new custom name. */
  const resolveProvider = async (): Promise<string | null> => {
    if (!provider) return null;
    const existing = (wanted: string) =>
      providers.data?.find((p) => p.name.toLowerCase() === wanted.toLowerCase())?.id;
    if (provider === CUSTOM) {
      const wanted = customProvider.trim();
      return existing(wanted) ?? (await createProvider.mutateAsync({ name: wanted, integration: "none" })).id;
    }
    if (provider.startsWith(BUILTIN_PREFIX)) {
      const builtin = builtins.data?.find((b) => `${BUILTIN_PREFIX}${b.integration}` === provider);
      if (!builtin) return null;
      return existing(builtin.name) ?? (await createProvider.mutateAsync(builtin)).id;
    }
    return provider;
  };

  const submit = async () => {
    setSubmitted(true);
    if (!valid || !wrapper) return;
    let providerId: string | null;
    try {
      providerId = await resolveProvider();
    } catch {
      return; // shown from createProvider.error
    }
    const body = {
      name: name.trim(),
      wrapper,
      provider_id: providerId,
      currency: currency.trim().toUpperCase(),
      owner_person_id: owner === JOINT ? null : owner,
      include_in_planner: planner,
      tag_ids: tagIds,
    };
    if (account) {
      update.mutate(
        { id: account.id, ...body, ...(kindLocked ? {} : { kind }) },
        { onSuccess: (saved) => onDone(saved) },
      );
    } else {
      create.mutate({ ...body, kind }, { onSuccess: (saved) => onDone(saved) });
    }
  };

  const householdProviders = providers.data ?? [];
  const providerOptions = [
    ...householdProviders.map((p) => ({ value: p.id, label: p.name })),
    // Built-in brokers the household hasn't added yet.
    ...(builtins.data ?? [])
      .filter((b) => !householdProviders.some((p) => p.integration === b.integration || p.name === b.name))
      .map((b) => ({ value: `${BUILTIN_PREFIX}${b.integration}`, label: b.name })),
    { value: CUSTOM, label: "Add a custom provider…" },
  ];

  const ownerOptions = [
    ...(people.data ?? []).map((p) => ({ value: p.id, label: p.name })),
    { value: JOINT, label: "Joint" },
  ];

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">
        {account ? `Edit ${account.name}` : "Add an account"}
      </Text>
      <TextField
        label="Name"
        value={name}
        onChangeText={setName}
        maxLength={120}
        placeholder="e.g. Alex ISA"
        error={submitted ? errors.name : null}
      />
      <View className="flex-row flex-wrap gap-4">
        <Select
          label="Type"
          value={wrapper}
          options={options(WRAPPER_LABELS, WRAPPER_ORDER)}
          onChange={chooseWrapper}
          error={submitted ? errors.wrapper : null}
          className="min-w-[200px] flex-1"
        />
        <Select
          label="Owner"
          value={owner}
          options={ownerOptions}
          onChange={setOwner}
          error={submitted ? errors.owner : null}
          hint={people.data?.length ? undefined : "Add people in Settings to assign owners."}
          className="min-w-[200px] flex-1"
        />
      </View>
      <View className="flex-row flex-wrap gap-4">
        <Select
          label="Provider"
          value={provider}
          options={providerOptions}
          onChange={setProvider}
          allowEmpty
          placeholder="No provider"
          onClear={() => setProvider("")}
          hint="Your broker, platform, bank or pension provider. Manage them in Settings."
          className="min-w-[200px] flex-1"
        />
        {provider === CUSTOM ? (
          <TextField
            label="Provider name"
            value={customProvider}
            onChangeText={setCustomProvider}
            maxLength={120}
            placeholder="e.g. your pension provider"
            error={submitted ? errors.provider : null}
            className="min-w-[200px] flex-1"
          />
        ) : null}
        <TextField
          label="Currency"
          value={currency}
          onChangeText={(v) => setCurrency(v.toUpperCase())}
          maxLength={3}
          autoCapitalize="characters"
          error={submitted ? errors.currency : null}
          className="w-32"
        />
      </View>
      <SegmentedControl
        label="Tracking"
        options={options(ACCOUNT_KIND_LABELS)}
        value={kind}
        onChange={(value) => {
          setKind(value);
          setKindTouched(true);
        }}
        disabled={kindLocked}
      />
      <Text className="-mt-2 text-sm text-slate-500">
        {kindLocked
          ? "This account already has data, so its tracking can't change."
          : kind === "ledger"
            ? "Record buys, sells, dividends and cash; holdings and values are derived."
            : "Enter its value from time to time, e.g. from a pension statement."}
      </Text>

      <View className="gap-2">
        <Text className="text-sm font-medium text-slate-700">Tags</Text>
        <View className="flex-row flex-wrap gap-x-6 gap-y-2">
          {(tags.data ?? []).map((tag) => (
            <Checkbox
              key={tag.id}
              label={tag.name}
              checked={tagIds.includes(tag.id)}
              onChange={(checked) =>
                setTagIds((ids) => (checked ? [...ids, tag.id] : ids.filter((id) => id !== tag.id)))
              }
            />
          ))}
        </View>
        <View className="flex-row items-end gap-2">
          <TextField
            label="New tag"
            value={newTag}
            onChangeText={setNewTag}
            maxLength={60}
            placeholder="e.g. Bridge to pension age"
            className="flex-1"
          />
          <Button
            title="Add tag"
            variant="secondary"
            disabled={!newTag.trim()}
            loading={createTag.isPending}
            onPress={() =>
              createTag.mutate(newTag.trim(), {
                onSuccess: (tag) => {
                  setTagIds((ids) => [...ids, tag.id]);
                  setNewTag("");
                },
              })
            }
          />
        </View>
        {createTag.error ? <Notice tone="error" message={createTag.error.message} /> : null}
      </View>

      <Checkbox
        label="Include in the retirement planner"
        checked={planner}
        onChange={(value) => {
          setPlanner(value);
          setPlannerTouched(true);
        }}
        hint="Your home is excluded by default; DB pensions are modelled as income instead."
      />
      {createProvider.error ? <Notice tone="error" message={createProvider.error.message} /> : null}
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button
          title={account ? "Save" : "Add account"}
          onPress={() => void submit()}
          loading={mutation.isPending || createProvider.isPending}
        />
        <Button
          title="Cancel"
          variant="secondary"
          onPress={() => onDone()}
          disabled={mutation.isPending || createProvider.isPending}
        />
      </View>
    </View>
  );
}
