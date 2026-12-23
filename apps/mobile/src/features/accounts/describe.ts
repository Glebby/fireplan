import type { Account, Person } from "@fireplan/api-client";

import { WRAPPER_LABELS } from "@/lib/labels";

export function ownerName(account: Account, people: Person[] | undefined): string {
  if (!account.owner_person_id) return "Joint";
  return people?.find((p) => p.id === account.owner_person_id)?.name ?? "Unknown owner";
}

export function accountSubtitle(account: Account, people: Person[] | undefined): string {
  return [WRAPPER_LABELS[account.wrapper], account.provider?.name, ownerName(account, people), account.currency]
    .filter(Boolean)
    .join(" · ");
}
