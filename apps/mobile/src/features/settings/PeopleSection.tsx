import type { Person, TaxRegion } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useDeletePerson, usePeople, useUpdatePerson } from "@/api/queries";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyRow,
  ErrorState,
  ListRow,
  LoadingState,
  Notice,
} from "@/components";
import { ageOn, formatDate } from "@/lib/dates";

import { PersonForm } from "./PersonForm";

export const TAX_REGION_LABELS: Record<TaxRegion, string> = {
  ruk: "England, Wales & NI",
  scotland: "Scotland",
};

type Editing = { mode: "create" } | { mode: "edit"; person: Person } | null;

export function PeopleSection() {
  const people = usePeople();
  const update = useUpdatePerson();
  const remove = useDeletePerson();
  const [editing, setEditing] = useState<Editing>(null);
  const [deleting, setDeleting] = useState<Person | null>(null);

  const list = people.data ?? [];

  return (
    <Card
      title="People"
      description="The people the planner models. Date of birth drives State Pension age, pension access age and the plan horizon. The primary person is the one whose retirement age the planner solves for."
      action={
        editing === null && people.isSuccess ? (
          <Button title="Add person" size="sm" onPress={() => setEditing({ mode: "create" })} />
        ) : null
      }
    >
      {editing ? (
        <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <PersonForm
            key={editing.mode === "edit" ? editing.person.id : "new"}
            person={editing.mode === "edit" ? editing.person : undefined}
            isFirst={list.length === 0}
            onDone={() => setEditing(null)}
          />
        </View>
      ) : null}

      {update.error ? (
        <Notice tone="error" message={update.error.message} className="mb-3" />
      ) : null}

      {people.isPending ? (
        <LoadingState />
      ) : people.isError ? (
        <ErrorState error={people.error} onRetry={() => void people.refetch()} />
      ) : list.length === 0 ? (
        editing ? null : <EmptyRow message="No people yet. Add yourself to get started." />
      ) : (
        <View>
          {list.map((person, index) => {
            const age = ageOn(person.date_of_birth);
            return (
              <ListRow
                key={person.id}
                last={index === list.length - 1}
                title={person.name}
                subtitle={[
                  `Born ${formatDate(person.date_of_birth)}`,
                  age !== null ? `age ${age}` : null,
                  `${TAX_REGION_LABELS[person.tax_region]} tax`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
                badges={person.is_primary ? <Badge label="Primary" tone="brand" /> : null}
                actions={
                  <>
                    {!person.is_primary ? (
                      <Button
                        title="Make primary"
                        variant="ghost"
                        size="sm"
                        accessibilityLabel={`Make ${person.name} primary`}
                        loading={update.isPending && update.variables.id === person.id}
                        onPress={() => update.mutate({ id: person.id, is_primary: true })}
                      />
                    ) : null}
                    <Button
                      title="Edit"
                      variant="secondary"
                      size="sm"
                      accessibilityLabel={`Edit ${person.name}`}
                      onPress={() => setEditing({ mode: "edit", person })}
                    />
                    <Button
                      title="Delete"
                      variant="secondary"
                      size="sm"
                      accessibilityLabel={`Delete ${person.name}`}
                      onPress={() => {
                        remove.reset();
                        setDeleting(person);
                      }}
                    />
                  </>
                }
              />
            );
          })}
        </View>
      )}

      <ConfirmDialog
        visible={deleting !== null}
        title={`Delete ${deleting?.name ?? "person"}?`}
        message={
          deleting?.is_primary && list.length > 1
            ? "They are the primary person; another person will become primary. This can't be undone."
            : "This removes them from the household's plans. This can't be undone."
        }
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          remove.mutate(deleting.id, {
            onSuccess: () => {
              if (editing?.mode === "edit" && editing.person.id === deleting.id) setEditing(null);
              setDeleting(null);
            },
          });
        }}
      />
    </Card>
  );
}
