import type { Invitation } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useCreateInvitation, useDeleteInvitation, useInvitations } from "@/api/queries";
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
  TextField,
} from "@/components";
import { useIsAdmin } from "@/features/auth/me-context";
import { formatDate } from "@/lib/dates";

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function InvitationsSection() {
  const isAdmin = useIsAdmin();
  if (!isAdmin) {
    return (
      <Card title="Invitations">
        <Notice message="Only household admins can invite new members." />
      </Card>
    );
  }
  return <AdminInvitations />;
}

function AdminInvitations() {
  const invitations = useInvitations(true);
  const create = useCreateInvitation();
  const remove = useDeleteInvitation();
  const [email, setEmail] = useState("");
  const [submitted, setSubmitted] = useState(false);
  const [invited, setInvited] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<Invitation | null>(null);

  const trimmed = email.trim();
  const emailError = !trimmed ? "Enter an email address." : !EMAIL.test(trimmed) ? "Enter a valid email address." : null;

  const invite = () => {
    setSubmitted(true);
    setInvited(null);
    if (emailError) return;
    create.mutate(trimmed, {
      onSuccess: (invitation) => {
        setInvited(invitation.email);
        setEmail("");
        setSubmitted(false);
      },
    });
  };

  const list = invitations.data ?? [];

  return (
    <Card
      title="Invitations"
      description="Invite someone by the email address they sign in with. They join this household on their first sign-in."
    >
      <View className="gap-3">
        <View className="flex-row flex-wrap items-start gap-3">
          <TextField
            label="Email"
            value={email}
            onChangeText={(value) => {
              setEmail(value);
              if (create.error) create.reset();
            }}
            placeholder="name@example.com"
            autoCapitalize="none"
            autoComplete="email"
            keyboardType="email-address"
            inputMode="email"
            onSubmitEditing={invite}
            error={submitted ? emailError : null}
            className="min-w-[220px] flex-1"
          />
          <Button title="Invite" onPress={invite} loading={create.isPending} className="mt-7" />
        </View>
        {create.error ? <Notice tone="error" message={create.error.message} /> : null}
        {invited ? <Notice tone="success" message={`Invitation created for ${invited}.`} /> : null}
      </View>

      <View className="mt-4">
        {invitations.isPending ? (
          <LoadingState />
        ) : invitations.isError ? (
          <ErrorState error={invitations.error} onRetry={() => void invitations.refetch()} />
        ) : list.length === 0 ? (
          <EmptyRow message="No invitations yet." />
        ) : (
          list.map((invitation, index) => {
            const accepted = invitation.accepted_at !== null;
            return (
              <ListRow
                key={invitation.id}
                last={index === list.length - 1}
                title={invitation.email}
                subtitle={
                  invitation.accepted_at
                    ? `Accepted ${formatDate(invitation.accepted_at)}`
                    : `Invited ${formatDate(invitation.created_at)}`
                }
                badges={
                  <Badge label={accepted ? "Accepted" : "Pending"} tone={accepted ? "success" : "warning"} />
                }
                actions={
                  accepted ? null : (
                    <Button
                      title="Revoke"
                      variant="secondary"
                      size="sm"
                      accessibilityLabel={`Revoke invitation for ${invitation.email}`}
                      onPress={() => {
                        remove.reset();
                        setRevoking(invitation);
                      }}
                    />
                  )
                }
              />
            );
          })
        )}
      </View>

      <ConfirmDialog
        visible={revoking !== null}
        title="Revoke invitation?"
        message={`${revoking?.email ?? "This person"} will no longer be able to join the household unless invited again.`}
        confirmLabel="Revoke"
        destructive
        loading={remove.isPending}
        error={remove.error}
        onCancel={() => setRevoking(null)}
        onConfirm={() => {
          if (!revoking) return;
          remove.mutate(revoking.id, {
            onSuccess: () => {
              setRevoking(null);
              create.reset();
              setInvited(null);
            },
          });
        }}
      />
    </Card>
  );
}
