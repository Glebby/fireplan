import { expect, test as base, type Page } from "@playwright/test";

import { ADMIN_EMAIL, ADMIN_PASSWORD, API_URL, APP_URL } from "./env";

const ALLOWED_ORIGINS = new Set([new URL(API_URL).origin, new URL(APP_URL).origin]);

/** A console error or failed response the test expects, e.g. the 401 when a session ends. */
export interface ExpectedError {
  /** Matched against the request URL's path (`/api/me`). */
  path: string | RegExp;
  status: number;
}

interface Fixtures {
  /** Errors this test expects; anything else fails it. Set with `expectErrors(...)`. */
  expectedErrors: ExpectedError[];
}

/**
 * `test.use({ expectedErrors: expectErrors(...) })`. A bare array in `test.use` would be read as
 * Playwright's `[value, options]` fixture tuple.
 */
export function expectErrors(...errors: ExpectedError[]): [ExpectedError[], { scope: "test" }] {
  return [errors, { scope: "test" }];
}

function matches(expected: ExpectedError, url: string, status: number): boolean {
  const { pathname } = new URL(url);
  const pathOk = typeof expected.path === "string" ? pathname === expected.path : expected.path.test(pathname);
  return pathOk && expected.status === status;
}

/**
 * Every test fails on an uncaught page error, a console error, an API response >= 400 it doesn't
 * expect, or a request to anywhere but the e2e app and API (which is blocked).
 */
export const test = base.extend<Fixtures>({
  expectedErrors: [[], { option: true }],

  page: async ({ page, context, expectedErrors }, use) => {
    const problems: string[] = [];

    // Context-wide, so popups and new tabs are blocked too; the app never opens one.
    context.on("page", (other) => problems.push(`unexpected new page: ${other.url()}`));
    await context.route("**/*", async (route) => {
      const url = new URL(route.request().url());
      if (url.protocol === "data:" || url.protocol === "blob:" || ALLOWED_ORIGINS.has(url.origin)) {
        await route.fallback();
        return;
      }
      problems.push(`request to another origin: ${url.origin}`);
      await route.abort("blockedbyclient");
    });
    page.on("pageerror", (error) => problems.push(`uncaught error: ${error.message}`));
    page.on("response", (response) => {
      if (response.status() < 400) return;
      if (!expectedErrors.some((e) => matches(e, response.url(), response.status()))) {
        problems.push(`HTTP ${response.status()} from ${new URL(response.url()).pathname}`);
      }
    });
    page.on("console", (message) => {
      if (message.type() !== "error") return;
      const text = message.text();
      // Chromium logs every HTTP error response like this, without the URL: the response
      // listener above judges those. Network failures (refused, blocked) still count.
      if (/^Failed to load resource: the server responded with a status of \d+/.test(text)) return;
      problems.push(`console error: ${text}`);
    });

    await use(page);

    expect(problems, "page errors, unexpected failed requests or console errors").toEqual([]);
  },
});

export { expect };

/** Skips the one-time "not financial advice" notice (it has its own test). */
export async function acknowledgeDisclaimer(page: Page): Promise<void> {
  await page.addInitScript(() => {
    window.localStorage.setItem("fireplan.disclaimer.v1", "2026-01-01T00:00:00.000Z");
  });
}

/** Signs in on the login screen (the page must be on `/login`). */
export async function signIn(page: Page, password = ADMIN_PASSWORD): Promise<void> {
  await page.getByLabel("Email").fill(ADMIN_EMAIL);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

/** Opens a page from the sidebar. */
export async function navigate(page: Page, label: string): Promise<void> {
  await page.getByRole("navigation").getByRole("link", { name: label, exact: true }).click();
  await expect(page.getByRole("heading", { name: label, exact: true })).toBeVisible();
}
