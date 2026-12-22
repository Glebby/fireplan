import type { Household } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useHousehold, useUpdateHousehold } from "@/api/queries";
import { Button, Card, Checkbox, ErrorState, LoadingState, Notice, Stat, TextField } from "@/components";
import { useIsAdmin } from "@/features/auth/me-context";

const JURISDICTIONS: Record<string, string> = { uk: "United Kingdom" };

export function HouseholdSection() {
  const household = useHousehold();
  const isAdmin = useIsAdmin();

  return (
    <Card
      title="Household"
      description={isAdmin ? undefined : "Only household admins can change these settings."}
    >
      {household.isPending ? (
        <LoadingState />
      ) : household.isError ? (
        <ErrorState error={household.error} onRetry={() => void household.refetch()} />
      ) : (
        <View className="gap-5">
          {isAdmin ? <HouseholdNameForm key={household.data.id} household={household.data} /> : (
            <Stat label="Name" value={household.data.name} />
          )}
          <View className="flex-row flex-wrap gap-8">
            <Stat label="Base currency" value={household.data.base_currency} />
            <Stat
              label="Jurisdiction"
              value={JURISDICTIONS[household.data.jurisdiction.toLowerCase()] ?? household.data.jurisdiction}
            />
            {isAdmin ? null : (
              <Stat label="Online instrument lookup" value={household.data.instrument_lookup_enabled ? "On" : "Off"} />
            )}
          </View>
          {isAdmin ? <LookupToggle household={household.data} /> : null}
        </View>
      )}
    </Card>
  );
}

function LookupToggle({ household }: { household: Household }) {
  const update = useUpdateHousehold();
  return (
    <View className="gap-2">
      <Checkbox
        label="Look up instruments online (Yahoo; EODHD if configured)"
        hint="Fund names, tickers and ISINs from your imports and searches are sent to find listings. Amounts and holdings never are."
        checked={household.instrument_lookup_enabled}
        disabled={update.isPending}
        onChange={(checked) => update.mutate({ instrument_lookup_enabled: checked })}
      />
      {update.error ? <Notice tone="error" message={update.error.message} /> : null}
    </View>
  );
}

function HouseholdNameForm({ household }: { household: Household }) {
  const [name, setName] = useState(household.name);
  const update = useUpdateHousehold();
  const trimmed = name.trim();
  const dirty = trimmed !== household.name;

  const save = () => {
    if (!trimmed || !dirty) return;
    update.mutate({ name: trimmed });
  };

  return (
    <View className="gap-3">
      <TextField
        label="Name"
        value={name}
        onChangeText={(value) => {
          setName(value);
          if (update.isSuccess || update.isError) update.reset();
        }}
        maxLength={200}
        onSubmitEditing={save}
        error={!trimmed ? "Enter a household name." : null}
      />
      {update.error ? <Notice tone="error" message={update.error.message} /> : null}
      {update.isSuccess && !dirty ? <Notice tone="success" message="Household name saved." /> : null}
      <Button
        title="Save"
        onPress={save}
        loading={update.isPending}
        disabled={!trimmed || !dirty}
        className="self-start"
      />
    </View>
  );
}
