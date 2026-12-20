import { createApiClient } from "@fireplan/api-client";

/**
 * API origin. `EXPO_PUBLIC_API_URL` is inlined at build time. When unset, development talks to
 * the local backend and production builds use the same origin (nginx serves the app and
 * proxies `/api`). Set it to an empty string to force same-origin explicitly.
 */
export const API_BASE_URL: string =
  process.env.EXPO_PUBLIC_API_URL ?? (__DEV__ ? "http://localhost:8000" : "");

export const api = createApiClient({ baseUrl: API_BASE_URL });
