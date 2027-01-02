import type { Account, Wrapper } from "@fireplan/api-client";

/** Owner key for accounts held jointly (`owner_person_id` null). */
export const JOINT = "joint";
/** Provider key for accounts without a provider. */
export const NO_PROVIDER = "none";

/**
 * Dashboard selection (ADR 0010). Within one grouping the choices are alternatives (OR);
 * across groupings they all apply (AND). An empty grouping doesn't filter.
 */
export interface Selection {
  owners: string[]; // person ids or JOINT
  wrappers: Wrapper[];
  providers: string[]; // provider ids or NO_PROVIDER
  tags: string[]; // tag ids: the account has any of them
  accounts: string[]; // account ids
}

export type Grouping = keyof Selection;

export const EMPTY_SELECTION: Selection = {
  owners: [],
  wrappers: [],
  providers: [],
  tags: [],
  accounts: [],
};

export function isEmptySelection(selection: Selection): boolean {
  return Object.values(selection).every((values: string[]) => values.length === 0);
}

export function ownerKey(account: Account): string {
  return account.owner_person_id ?? JOINT;
}

export function providerKey(account: Account): string {
  return account.provider?.id ?? NO_PROVIDER;
}

export function matches(account: Account, selection: Selection): boolean {
  const { owners, wrappers, providers, tags, accounts } = selection;
  return (
    (owners.length === 0 || owners.includes(ownerKey(account))) &&
    (wrappers.length === 0 || wrappers.includes(account.wrapper)) &&
    (providers.length === 0 || providers.includes(providerKey(account))) &&
    (tags.length === 0 || account.tags.some((t) => tags.includes(t.id))) &&
    (accounts.length === 0 || accounts.includes(account.id))
  );
}

export function selectedAccounts(accounts: Account[], selection: Selection): Account[] {
  return accounts.filter((a) => matches(a, selection));
}

/**
 * Account ids to send to the API: `undefined` for everything (no filter), otherwise the
 * matching ids, which may be empty when nothing matches (callers then skip the request: the API
 * treats a missing filter as "all accounts").
 */
export function selectionIds(accounts: Account[], selection: Selection): string[] | undefined {
  if (isEmptySelection(selection)) return undefined;
  return selectedAccounts(accounts, selection)
    .map((a) => a.id)
    .sort((a, b) => a.localeCompare(b));
}

export function toggle<K extends Grouping>(
  selection: Selection,
  grouping: K,
  value: Selection[K][number],
): Selection {
  const current = selection[grouping] as string[];
  const next = current.includes(value) ? current.filter((v) => v !== value) : [...current, value];
  return { ...selection, [grouping]: next };
}
