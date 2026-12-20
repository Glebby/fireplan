import type { User, UserRole } from "@fireplan/api-client";
import { useState } from "react";
import { View } from "react-native";

import { useMembers, useUpdateMember } from "@/api/queries";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyRow,
  ErrorState,
  ListRow,
  LoadingState,
} from "@/components";
import { useCurrentMe } from "@/features/auth/me-context";
import { formatDate } from "@/lib/dates";

interface PendingChange {
  member: User;
  change: { role: UserRole } | { is_active: boolean };
  title: string;
  message: string;
  confirmLabel: string;
  destructive: boolean;
}

function describe(member: User, change: PendingChange["change"], isSelf: boolean): PendingChange {
  const who = member.name ?? member.email;
  if ("role" in change) {
    const toAdmin = change.role === "admin";
    return {
      member,
      change,
      title: toAdmin ? `Make ${who} an admin?` : `Make ${who} a member?`,
      message: toAdmin
        ? "Admins can change household settings, manage members and send invitations."
        : isSelf
          ? "You will lose admin access to household settings, members and invitations."
          : "They will no longer be able to change household settings, members or invitations.",
      confirmLabel: toAdmin ? "Make admin" : "Make member",
      destructive: !toAdmin,
    };
  }
  return {
    member,
    change,
    title: change.is_active ? `Reactivate ${who}?` : `Deactivate ${who}?`,
    message: change.is_active
      ? "They will be able to sign in again."
      : isSelf
        ? "You will be signed out and unable to sign in again until another admin reactivates you."
        : "They will be unable to sign in until reactivated. Their data stays in the household.",
    confirmLabel: change.is_active ? "Reactivate" : "Deactivate",
    destructive: !change.is_active,
  };
}

export function MembersSection() {
  const me = useCurrentMe();
  const isAdmin = me.user.role === "admin";
  const members = useMembers();
  const update = useUpdateMember();
  const [pending, setPending] = useState<PendingChange | null>(null);

  const ask = (member: User, change: PendingChange["change"]) => {
    update.reset();
    setPending(describe(member, change, member.id === me.user.id));
  };

  const list = members.data ?? [];

  return (
    <Card
      title="Members"
      description={
        isAdmin
          ? "People who can sign in to this household."
          : "People who can sign in to this household. Only admins can change roles."
      }
    >
      {members.isPending ? (
        <LoadingState />
      ) : members.isError ? (
        <ErrorState error={members.error} onRetry={() => void members.refetch()} />
      ) : list.length === 0 ? (
        <EmptyRow message="No members." />
      ) : (
        <View>
          {list.map((member, index) => {
            const isSelf = member.id === me.user.id;
            return (
              <ListRow
                key={member.id}
                last={index === list.length - 1}
                title={member.name ?? member.email}
                subtitle={[
                  member.name ? member.email : null,
                  member.last_login_at
                    ? `Last sign-in ${formatDate(member.last_login_at)}`
                    : "Never signed in",
                ]
                  .filter(Boolean)
                  .join(" · ")}
                badges={
                  <>
                    <Badge
                      label={member.role === "admin" ? "Admin" : "Member"}
                      tone={member.role === "admin" ? "brand" : "neutral"}
                    />
                    {!member.is_active ? <Badge label="Deactivated" tone="warning" /> : null}
                    {isSelf ? <Badge label="You" /> : null}
                  </>
                }
                actions={
                  isAdmin ? (
                    <>
                      <Button
                        title={member.role === "admin" ? "Make member" : "Make admin"}
                        variant="secondary"
                        size="sm"
                        onPress={() =>
                          ask(member, { role: member.role === "admin" ? "member" : "admin" })
                        }
                      />
                      <Button
                        title={member.is_active ? "Deactivate" : "Reactivate"}
                        variant="secondary"
                        size="sm"
                        onPress={() => ask(member, { is_active: !member.is_active })}
                      />
                    </>
                  ) : null
                }
              />
            );
          })}
        </View>
      )}

      <ConfirmDialog
        visible={pending !== null}
        title={pending?.title ?? ""}
        message={pending?.message ?? ""}
        confirmLabel={pending?.confirmLabel}
        destructive={pending?.destructive}
        loading={update.isPending}
        error={update.error}
        onCancel={() => setPending(null)}
        onConfirm={() => {
          if (!pending) return;
          update.mutate({ id: pending.member.id, ...pending.change }, { onSuccess: () => setPending(null) });
        }}
      />
    </Card>
  );
}
