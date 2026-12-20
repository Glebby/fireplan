import type { Person, TaxRegion } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import { useCreatePerson, useUpdatePerson } from "@/api/queries";
import { Button, Checkbox, DateField, Notice, SegmentedControl, TextField } from "@/components";
import { todayIso, validateDateOfBirth } from "@/lib/dates";

const TAX_REGION_OPTIONS = [
  { value: "ruk", label: "England, Wales & NI" },
  { value: "scotland", label: "Scotland" },
] as const satisfies readonly { value: TaxRegion; label: string }[];

export interface PersonFormProps {
  /** Omit to create a new person. */
  person?: Person;
  /** No people exist yet, so this one will become primary regardless. */
  isFirst: boolean;
  onDone: () => void;
}

export function PersonForm({ person, isFirst, onDone }: PersonFormProps) {
  const [name, setName] = useState(person?.name ?? "");
  const [dateOfBirth, setDateOfBirth] = useState(person?.date_of_birth ?? "");
  const [taxRegion, setTaxRegion] = useState<TaxRegion>(person?.tax_region ?? "ruk");
  const [isPrimary, setIsPrimary] = useState(person?.is_primary ?? isFirst);
  const [submitted, setSubmitted] = useState(false);

  const create = useCreatePerson();
  const update = useUpdatePerson();
  const mutation = person ? update : create;

  const nameError = !name.trim() ? "Enter a name." : null;
  const dobError = validateDateOfBirth(dateOfBirth);
  // The API refuses to unset primary directly; another person must be made primary instead.
  const primaryLocked = person ? person.is_primary : isFirst;

  const submit = () => {
    setSubmitted(true);
    if (nameError || dobError) return;
    const fields = { name: name.trim(), date_of_birth: dateOfBirth.trim(), tax_region: taxRegion };
    if (person) {
      update.mutate(
        { id: person.id, ...fields, ...(isPrimary && !person.is_primary ? { is_primary: true } : {}) },
        { onSuccess: onDone },
      );
    } else {
      create.mutate({ ...fields, is_primary: isPrimary }, { onSuccess: onDone });
    }
  };

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">
        {person ? `Edit ${person.name}` : "Add a person"}
      </Text>
      <TextField
        label="Name"
        value={name}
        onChangeText={setName}
        maxLength={200}
        autoComplete="name"
        error={submitted ? nameError : null}
      />
      <DateField
        label="Date of birth"
        value={dateOfBirth}
        onChange={setDateOfBirth}
        max={todayIso()}
        error={submitted ? dobError : null}
      />
      <SegmentedControl
        label="Income tax region"
        options={TAX_REGION_OPTIONS}
        value={taxRegion}
        onChange={setTaxRegion}
      />
      <Checkbox
        label="Primary person"
        checked={isPrimary}
        onChange={setIsPrimary}
        disabled={primaryLocked}
        hint={
          person?.is_primary
            ? "To change this, make another person primary."
            : isFirst
              ? "The first person added is always primary."
              : "The planner solves for this person's retirement age."
        }
      />
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title={person ? "Save" : "Add person"} onPress={submit} loading={mutation.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={mutation.isPending} />
      </View>
    </View>
  );
}
