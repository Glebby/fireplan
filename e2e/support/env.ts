/**
 * Where the e2e API and app run. Both are on 127.0.0.1 (never `localhost`): the session cookie
 * set by the API is then same-site for the app, as it is behind nginx in production.
 * `server/run_api.py` and `scripts/*.mjs` read the same variables with the same defaults.
 */
export const API_PORT = Number(process.env.FIREPLAN_E2E_API_PORT ?? 8010);
export const APP_PORT = Number(process.env.FIREPLAN_E2E_APP_PORT ?? 8090);
export const API_URL = `http://127.0.0.1:${API_PORT}`;
export const APP_URL = `http://127.0.0.1:${APP_PORT}`;

/** The demo household's admin (fictional, test-only; see `server/run_api.py`). */
export const ADMIN_EMAIL = "demo@example.com";
export const ADMIN_PASSWORD = "e2e-password-not-a-secret";

/** Signed-in browser state shared by most specs, written by `auth.setup.ts`. */
export const AUTH_FILE = ".auth/admin.json";
