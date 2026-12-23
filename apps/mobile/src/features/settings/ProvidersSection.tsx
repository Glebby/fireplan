import type { Provider, ProviderIntegration } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import {
  useAccountProviders,
  useCreateProvider,
  useDeleteProvider,
  useUpdateProvider,
} from "@/api/portfolio";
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
  Select,
  TextField,
} from "@/components";
import { PROVIDER_INTEGRATION_LABELS, options } from "@/lib/labels";

type Editing = { mode: "create" } | { mode: "edit"; provider: Provider } | null;

function ProviderForm({ provider, onDone }: { provider?: Provider; onDone: () => void }) {
  const create = useCreateProvider();
  const update = useUpdateProvider();
  const mutation = provider ? update : create;
  const [name, setName] = useState(provider?.name ?? "");
  const [integration, setIntegration] = useState<ProviderIntegration>(provider?.integration ?? "none");
  const [submitted, setSubmitted] = useState(false);
  const error = !name.trim() ? "Enter a name." : null;

  const submit = () => {
    setSubmitted(true);
    if (error) return;
    const body = { name: name.trim(), integration };
    if (provider) update.mutate({ id: provider.id, ...body }, { onSuccess: onDone });
    else create.mutate(body, { onSuccess: onDone });
  };

  return (
    <View className="gap-4">
      <Text className="text-base font-semibold text-slate-900">
        {provider ? `Edit ${provider.name}` : "Add a provider"}
      </Text>
      <View className="flex-row flex-wrap gap-4">
        <TextField
          label="Name"
          value={name}
          onChangeText={setName}
          maxLength={120}
          placeholder="e.g. your pension provider"
          error={submitted ? error : null}
          className="min-w-[220px] flex-1"
        />
        <Select
          label="Integration"
          value={integration}
          options={options(PROVIDER_INTEGRATION_LABELS)}
          onChange={setIntegration}
          hint="Which broker's import formats (and, for IBKR, sync) apply to its accounts."
          className="min-w-[220px] flex-1"
        />
      </View>
      {mutation.error ? <Notice tone="error" message={mutation.error.message} /> : null}
      <View className="flex-row gap-3">
        <Button title={provider ? "Save" : "Add provider"} onPress={submit} loading={mutation.isPending} />
        <Button title="Cancel" variant="secondary" onPress={onDone} disabled={mutation.isPending} />
      </View>
    </View>
  );
}

export function ProvidersSection() {
  const providers = useAccountProviders();
  const remove = useDeleteProvider();
  const [editing, setEditing] = useState<Editing>(null);
  const [deleting, setDeleting] = useState<Provider | null>(null);
  const list = providers.data ?? [];

  return (
    <Card
      title="Providers"
      description="The brokers, platforms, banks and pension providers your accounts are held with. AJ Bell, Hargreaves Lansdown and Interactive Brokers have integrations; anything else is a custom provider. Pick providers in the account form."
      action={
        editing === null && providers.isSuccess ? (
          <Button title="Add provider" size="sm" onPress={() => setEditing({ mode: "create" })} />
        ) : null
      }
    >
      {editing ? (
        <View className="mb-4 rounded-lg border border-slate-200 bg-slate-50 p-4">
          <ProviderForm
            key={editing.mode === "edit" ? editing.provider.id : "new"}
            provider={editing.mode === "edit" ? editing.provider : undefined}
            onDone={() => setEditing(null)}
          />
        </View>
      ) : null}

      {providers.isPending ? (
        <LoadingState />
      ) : providers.isError ? (
        <ErrorState error={providers.error} onRetry={() => void providers.refetch()} />
      ) : list.length === 0 ? (
        editing ? null : <EmptyRow message="No providers yet. Add one here or when you add an account." />
      ) : (
        <View>
          {list.map((provider, index) => (
            <ListRow
              key={provider.id}
              last={index === list.length - 1}
              title={provider.name}
              subtitle={provider.accounts === 1 ? "1 account" : `${provider.accounts} accounts`}
              badges={
                provider.integration !== "none" ? (
                  <Badge label={PROVIDER_INTEGRATION_LABELS[provider.integration]} tone="brand" />
                ) : null
              }
              actions={
                <>
                  <Button
                    title="Edit"
                    variant="secondary"
                    size="sm"
                    accessibilityLabel={`Edit ${provider.name}`}
                    onPress={() => setEditing({ mode: "edit", provider })}
                  />
                  <Button
                    title="Delete"
                    variant="secondary"
                    size="sm"
                    accessibilityLabel={`Delete ${provider.name}`}
                    disabled={provider.accounts > 0}
                    onPress={() => {
                      remove.reset();
                      setDeleting(provider);
                    }}
                  />
                </>
              }
            />
          ))}
        </View>
      )}

      <ConfirmDialog
        visible={deleting !== null}
        title={`Delete ${deleting?.name ?? "provider"}?`}
        message="No accounts use it. This can't be undone."
        confirmLabel="Delete"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          remove.mutate(deleting.id, {
            onSuccess: () => {
              if (editing?.mode === "edit" && editing.provider.id === deleting.id) setEditing(null);
              setDeleting(null);
            },
          });
        }}
      />
    </Card>
  );
}
