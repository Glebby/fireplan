import type { Provider, ProviderIntegration } from "@fireplan/api-client";
import { useState } from "react";
import { Text, View } from "react-native";

import {
  useAccountProviders,
  useClearProviderCredentials,
  useCreateProvider,
  useDeleteProvider,
  useSetProviderCredentials,
  useSyncProvider,
  useTestProviderCredentials,
  useUpdateProvider,
} from "@/api/portfolio";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  DeleteDialog,
  EmptyRow,
  ErrorState,
  FormActions,
  ListRow,
  LoadingState,
  Notice,
  Select,
  TextField,
} from "@/components";
import { useIsAdmin } from "@/features/auth/me-context";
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
      <FormActions
        submitLabel={provider ? "Save" : "Add provider"}
        onSubmit={submit}
        onCancel={onDone}
        pending={mutation.isPending}
      />
    </View>
  );
}

function FlexCredentialsForm({ provider, onDone }: { provider: Provider; onDone: () => void }) {
  const save = useSetProviderCredentials();
  const [token, setToken] = useState("");
  const [queryId, setQueryId] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const tokenError = !/^[A-Za-z0-9]{1,100}$/.test(token.trim()) ? "Paste the token IBKR generated." : null;
  const queryError = !/^\d{1,20}$/.test(queryId.trim()) ? "The query's number, from the list of Flex Queries." : null;

  const submit = () => {
    setSubmitted(true);
    if (tokenError || queryError) return;
    save.mutate({ id: provider.id, token: token.trim(), query_id: queryId.trim() }, { onSuccess: onDone });
  };

  return (
    <View className="gap-4">
      <View className="flex-row flex-wrap gap-4">
        <TextField
          label="Flex token"
          value={token}
          onChangeText={setToken}
          maxLength={100}
          secureTextEntry
          autoComplete="off"
          hint="IBKR Client Portal: Performance & Reports > Flex Queries > Flex Web Service Configuration."
          error={submitted ? tokenError : null}
          className="min-w-[220px] flex-1"
        />
        <TextField
          label="Query ID"
          value={queryId}
          onChangeText={setQueryId}
          maxLength={20}
          keyboardType="number-pad"
          hint="Your Activity Flex Query's ID."
          error={submitted ? queryError : null}
          className="min-w-[180px] flex-1"
        />
      </View>
      {save.error ? <Notice tone="error" message={save.error.message} /> : null}
      <FormActions submitLabel="Save token" onSubmit={submit} onCancel={onDone} pending={save.isPending} />
    </View>
  );
}

function FlexSync({ provider }: { provider: Provider }) {
  const isAdmin = useIsAdmin();
  const clear = useClearProviderCredentials();
  const test = useTestProviderCredentials();
  const sync = useSyncProvider();
  const [editing, setEditing] = useState(false);
  const [confirmOff, setConfirmOff] = useState(false);
  const reset = () => [clear, test, sync].forEach((m) => m.reset());
  const error = [test, sync].map((m) => m.error).find(Boolean);

  if (editing) {
    return <FlexCredentialsForm provider={provider} onDone={() => setEditing(false)} />;
  }
  return (
    <View className="gap-3">
      <Text className="text-sm text-slate-600">
        {provider.has_credentials
          ? "Flex Web Service: fetched every evening into the accounts with a matching IBKR account ID, and committed when every row resolves. Otherwise the import waits in Imports for review."
          : isAdmin
            ? "Flex Web Service: not set up. Save a Flex token and your Activity Flex Query's ID to sync statements every evening (see docs/ibkr-flex-setup.md)."
            : "Flex Web Service: not set up. A household admin can set it up to sync statements every evening."}
      </Text>
      <View className="flex-row flex-wrap items-center gap-2">
        {provider.has_credentials ? <Badge label="Sync on" tone="success" /> : null}
        {isAdmin ? (
          <Button
            title={provider.has_credentials ? "Replace token" : "Set up sync"}
            variant="secondary"
            size="sm"
            accessibilityLabel={`${provider.has_credentials ? "Replace token for" : "Set up sync for"} ${provider.name}`}
            onPress={() => {
              reset();
              setEditing(true);
            }}
          />
        ) : null}
        {provider.has_credentials ? (
          <>
            <Button
              title="Test"
              variant="secondary"
              size="sm"
              accessibilityLabel={`Test the Flex token for ${provider.name}`}
              loading={test.isPending}
              onPress={() => {
                reset();
                test.mutate(provider.id);
              }}
            />
            <Button
              title="Sync now"
              size="sm"
              accessibilityLabel={`Sync ${provider.name} now`}
              loading={sync.isPending}
              onPress={() => {
                reset();
                sync.mutate(provider.id);
              }}
            />
            {isAdmin ? (
              <Button
                title="Turn off"
                variant="secondary"
                size="sm"
                accessibilityLabel={`Turn off sync for ${provider.name}`}
                onPress={() => {
                  reset();
                  setConfirmOff(true);
                }}
              />
            ) : null}
          </>
        ) : null}
      </View>
      {test.isSuccess ? <Notice tone="success" message="IBKR accepted the token and query ID." /> : null}
      {sync.isSuccess ? (
        <Notice tone="success" message="Sync started. Its result shows under Market data on the dashboard; imports it couldn't commit wait in Imports." />
      ) : null}
      {error ? <Notice tone="error" message={error.message} /> : null}
      <ConfirmDialog
        visible={confirmOff}
        title={`Turn off the sync for ${provider.name}?`}
        message="The saved Flex token and query ID are deleted. Imports already made stay. To sync again, save a token again."
        confirmLabel="Turn off"
        destructive
        loading={clear.isPending}
        error={clear.error}
        onCancel={() => setConfirmOff(false)}
        onConfirm={() => clear.mutate(provider.id, { onSuccess: () => setConfirmOff(false) })}
      />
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
            <View key={provider.id}>
              <ListRow
                last={index === list.length - 1 || provider.integration === "ibkr"}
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
              {provider.integration === "ibkr" ? (
                <View className={`pb-4 ${index === list.length - 1 ? "" : "border-b border-slate-100"}`}>
                  <FlexSync provider={provider} />
                </View>
              ) : null}
            </View>
          ))}
        </View>
      )}

      <DeleteDialog
        item={deleting}
        message="No accounts use it. This can't be undone."
        mutation={remove}
        onClose={() => setDeleting(null)}
        onDeleted={(provider) => {
          if (editing?.mode === "edit" && editing.provider.id === provider.id) setEditing(null);
        }}
      />
    </Card>
  );
}
