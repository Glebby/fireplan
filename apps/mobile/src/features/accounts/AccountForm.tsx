import type { Account, AccountKind, Wrapper } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useCreateAccount, useCreateTag, useTags, useUpdateAccount } from "@/api/portfolio";
import { usePeople } from "@/api/queries";
import {
  Button,
  Checkbox,
  FormActions,
  Notice,
  SegmentedControl,
  Select,
  TextField,
} from "@/components";
import { useCurrentMe } from "@/features/auth/me-context";
import { ACCOUNT_KIND_LABELS, WRAPPER_LABELS, WRAPPER_ORDER, options } from "@/lib/labels";

import { ProviderPicker, useProviderChoice } from "./ProviderPicker";

const MANUAL_BY_DEFAULT: Wrapper[] = ["workplace_dc", "db_pension", "cash", "property"];
const EXCLUDED_BY_DEFAULT: Wrapper[] = ["property", "db_pension"];
const JOINT = "joint";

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
  const provider = useProviderChoice(account?.provider?.id ?? "");
  const create = useCreateAccount();
  const update = useUpdateAccount();
  const mutation = account ? update : create;

  const [name, setName] = useState(account?.name ?? "");
  const [wrapper, setWrapper] = useState<Wrapper | "">(account?.wrapper ?? "");
  const [kind, setKind] = useState<AccountKind>(account?.kind ?? "ledger");
  const [kindTouched, setKindTouched] = useState(Boolean(account));
  const [currency, setCurrency] = useState(account?.currency ?? me.household.base_currency);
  const [owner, setOwner] = useState<string>(account ? (account.owner_person_id ?? JOINT) : "");
  const [tagIds, setTagIds] = useState<string[]>(account?.tags.map((t) => t.id) ?? []);
  const [planner, setPlanner] = useState(account?.include_in_planner ?? true);
  const [plannerTouched, setPlannerTouched] = useState(Boolean(account));
  const [brokerId, setBrokerId] = useState(account?.broker_account_id ?? "");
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
    provider: provider.error,
    brokerId: /^[A-Za-z0-9_-]{0,32}$/.test(brokerId.trim()) ? null : "Letters and digits only, e.g. U1234567.",
  };
  // Shown for IBKR accounts, and for accounts that have or had one (so it can be changed or
  // cleared without the field disappearing while it's empty).
  // The value the form opened with (like `brokerId`'s initial state), not the latest prop: a
  // refetch while the form is open mustn't turn an untouched field into a change.
  const [savedBrokerId] = useState(account?.broker_account_id ?? null);
  const showBrokerId = provider.integration === "ibkr" || Boolean(savedBrokerId) || Boolean(brokerId.trim());
  const brokerIdValue = brokerId.trim().toUpperCase() || null;
  const valid = !Object.values(errors).some(Boolean);

  const submit = async () => {
    setSubmitted(true);
    if (!valid || !wrapper || !provider.ready) return;
    let providerId: string | null;
    try {
      providerId = await provider.resolve();
    } catch {
      return; // shown by the picker (a conflict or provider.create.error)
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
      // Only when changed here: an upload may have saved one since this form opened.
      const brokerChange = brokerIdValue !== savedBrokerId ? { broker_account_id: brokerIdValue } : {};
      update.mutate(
        { id: account.id, ...body, ...brokerChange, ...(kindLocked ? {} : { kind }) },
        { onSuccess: (saved) => onDone(saved) },
      );
    } else {
      create.mutate({ ...body, broker_account_id: brokerIdValue, kind }, { onSuccess: (saved) => onDone(saved) });
    }
  };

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
        <ProviderPicker choice={provider} submitted={submitted} />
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
      {showBrokerId ? (
        <TextField
          label="IBKR account ID"
          value={brokerId}
          onChangeText={(v) => setBrokerId(v.toUpperCase())}
          maxLength={32}
          autoCapitalize="characters"
          placeholder="e.g. U1234567"
          hint="Which statement in a Flex Query file is this account's. Leave empty: the first upload fills it in."
          error={submitted ? errors.brokerId : null}
        />
      ) : null}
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
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <FormActions
        submitLabel={account ? "Save" : "Add account"}
        onSubmit={() => void submit()}
        onCancel={() => onDone()}
        pending={mutation.isPending || provider.resolving}
        disabled={!provider.ready}
      />
    </View>
  );
}
