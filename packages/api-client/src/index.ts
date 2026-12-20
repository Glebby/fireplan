import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type { components, paths };

type Schemas = components["schemas"];
export type AuthProviders = Schemas["AuthProviders"];
export type Me = Schemas["MeOut"];
export type User = Schemas["UserOut"];
export type Household = Schemas["HouseholdOut"];
export type HouseholdUpdate = Schemas["HouseholdUpdate"];
export type Invitation = Schemas["InvitationOut"];
export type Person = Schemas["PersonOut"];
export type PersonCreate = Schemas["PersonCreate"];
export type PersonUpdate = Schemas["PersonUpdate"];
export type TaxRegion = Schemas["TaxRegion"];
export type UserRole = Schemas["UserRole"];

/** Header the API requires on state-changing cookie-authenticated requests (CSRF defence). */
export const CLIENT_HEADER = "X-Fireplan-Client";

export interface ApiClientOptions {
  /** API origin, e.g. "http://localhost:8000". Empty string = same origin (production). */
  baseUrl: string;
  /** Native clients (v2) pass a session token instead of relying on cookies. */
  bearerToken?: string;
}

export function createApiClient({ baseUrl, bearerToken }: ApiClientOptions) {
  const headers: Record<string, string> = { [CLIENT_HEADER]: "app" };
  if (bearerToken) headers.Authorization = `Bearer ${bearerToken}`;
  return createClient<paths>({ baseUrl, credentials: "include", headers });
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** URL to navigate the browser to (not fetch) to start an OIDC login. */
export function loginUrl(baseUrl: string, providerId: string, next = "/"): string {
  return `${baseUrl}/api/auth/login/${encodeURIComponent(providerId)}?next=${encodeURIComponent(next)}`;
}
