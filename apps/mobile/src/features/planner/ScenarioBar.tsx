import type { Scenario, ScenarioParams } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import {
  useCreateScenario,
  useDeleteScenario,
  usePinScenario,
  useUpdateScenario,
} from "@/api/planner";
import { Badge, Button, Card, ConfirmDialog, Notice, Select, TextField } from "@/components";
import { formatDate } from "@/lib/dates";

type NameEdit = { mode: "save-as" | "rename"; name: string } | null;

export interface ScenarioBarProps {
  scenarios: Scenario[];
  selected: Scenario;
  draft: ScenarioParams;
  dirty: boolean;
  onSelect: (id: string) => void;
  onDiscard: () => void;
}

export function ScenarioBar({ scenarios, selected, draft, dirty, onSelect, onDiscard }: ScenarioBarProps) {
  const create = useCreateScenario();
  const update = useUpdateScenario();
  const remove = useDeleteScenario();
  const pin = usePinScenario();
  const [nameEdit, setNameEdit] = useState<NameEdit>(null);
  const [deleting, setDeleting] = useState(false);
  const error = create.error ?? update.error ?? pin.error;

  const submitName = () => {
    if (!nameEdit || !nameEdit.name.trim()) return;
    const name = nameEdit.name.trim();
    if (nameEdit.mode === "save-as") {
      create.mutate(
        { name, params: draft, is_default: false },
        {
          onSuccess: (scenario) => {
            setNameEdit(null);
            onSelect(scenario.id);
          },
        },
      );
    } else {
      update.mutate({ id: selected.id, name }, { onSuccess: () => setNameEdit(null) });
    }
  };

  return (
    <Card>
      <View className="gap-3">
        <View className="flex-row flex-wrap items-end gap-3">
          <Select<string>
            label="Scenario"
            value={selected.id}
            options={scenarios.map((s) => ({ value: s.id, label: s.is_default ? `${s.name} (default)` : s.name }))}
            onChange={onSelect}
            disabled={dirty}
            hint={dirty ? "Save or discard your changes to switch scenario." : undefined}
            className="min-w-[220px] flex-1"
          />
          <View className="flex-row flex-wrap gap-2 pb-0.5">
            {dirty ? (
              <>
                <Button
                  title="Save"
                  size="sm"
                  loading={update.isPending}
                  onPress={() => update.mutate({ id: selected.id, params: draft })}
                />
                <Button title="Discard" size="sm" variant="secondary" onPress={onDiscard} />
              </>
            ) : null}
            <Button
              title="Save as new…"
              size="sm"
              variant="secondary"
              onPress={() => setNameEdit({ mode: "save-as", name: `${selected.name} (copy)` })}
            />
          </View>
        </View>
        <View className="flex-row flex-wrap items-center gap-2">
          {selected.is_default ? <Badge label="Default" tone="brand" /> : null}
          {selected.pinned && selected.snapshot_at ? (
            <Badge label={`Pots frozen ${formatDate(selected.snapshot_at.slice(0, 10))}`} tone="warning" />
          ) : (
            <Badge label="Live portfolio" />
          )}
          {dirty ? <Badge label="Unsaved changes" tone="warning" /> : null}
          <View className="flex-1" />
          <Button title="Rename" size="sm" variant="ghost" onPress={() => setNameEdit({ mode: "rename", name: selected.name })} />
          {!selected.is_default ? (
            <Button
              title="Make default"
              size="sm"
              variant="ghost"
              loading={update.isPending && update.variables?.is_default === true}
              onPress={() => update.mutate({ id: selected.id, is_default: true })}
            />
          ) : null}
          <Button
            title={selected.pinned ? "Follow live portfolio" : "Freeze pots"}
            size="sm"
            variant="ghost"
            loading={pin.isPending}
            accessibilityLabel={
              selected.pinned ? "Use the live portfolio again" : "Freeze today's pots into this scenario"
            }
            onPress={() => pin.mutate({ id: selected.id, pin: !selected.pinned })}
          />
          <Button
            title="Delete"
            size="sm"
            variant="ghost"
            disabled={scenarios.length <= 1}
            onPress={() => {
              remove.reset();
              setDeleting(true);
            }}
          />
        </View>
        {nameEdit ? (
          <View className="flex-row flex-wrap items-end gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <TextField
              label={nameEdit.mode === "save-as" ? "New scenario name" : "Name"}
              value={nameEdit.name}
              onChangeText={(name) => setNameEdit({ ...nameEdit, name })}
              onSubmitEditing={submitName}
              autoFocus
              className="min-w-[220px] flex-1"
            />
            <Button
              title={nameEdit.mode === "save-as" ? "Create" : "Rename"}
              loading={create.isPending || update.isPending}
              disabled={!nameEdit.name.trim()}
              onPress={submitName}
            />
            <Button title="Cancel" variant="secondary" onPress={() => setNameEdit(null)} />
          </View>
        ) : null}
        {error ? <Notice tone="error" message={error.message} /> : null}
      </View>
      <ConfirmDialog
        visible={deleting}
        title={`Delete “${selected.name}”?`}
        message={
          selected.is_default
            ? "It is the default scenario; another one becomes the default. This can't be undone."
            : "This can't be undone."
        }
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setDeleting(false)}
        onConfirm={() =>
          remove.mutate(selected.id, {
            onSuccess: () => {
              setDeleting(false);
              const next = scenarios.find((s) => s.id !== selected.id);
              if (next) onSelect(next.id);
            },
          })
        }
      />
    </Card>
  );
}
