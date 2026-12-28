import type { Page } from "@playwright/test";

import { acknowledgeDisclaimer, expect, expectErrors, navigate, signIn, test } from "../support/fixtures";

// Each test here starts signed out and signs in itself, so logging out doesn't end the session
// that the other specs share.
test.use({
  storageState: { cookies: [], origins: [] },
  expectedErrors: expectErrors({ path: "/api/me", status: 401 }),
});

const signInButton = (page: Page) => page.getByRole("button", { name: "Sign in" });
const dashboard = (page: Page) => page.getByRole("heading", { name: "Dashboard", exact: true });

test("the disclaimer shows until it is acknowledged", async ({ page }) => {
  await page.goto("/login");
  const notice = page.getByRole("heading", { name: "fireplan is not financial advice" });
  await expect(notice).toBeVisible();
  await page.getByRole("button", { name: "I understand" }).click();
  await expect(notice).toBeHidden();

  await page.reload();
  await expect(signInButton(page)).toBeVisible();
  await expect(notice).toBeHidden();
});

test.describe("signed out", () => {
  test.beforeEach(async ({ page }) => {
    await acknowledgeDisclaimer(page);
  });

  test("a deep link goes to the login screen and back after signing in", async ({ page }) => {
    await page.goto("/imports");
    await expect(page).toHaveURL(/\/login\?next=%2Fimports$/);
    await signIn(page);
    await expect(page).toHaveURL(/\/imports$/);
    await expect(page.getByRole("heading", { name: "Imports", exact: true })).toBeVisible();
  });

  test.describe(() => {
    test.use({
      expectedErrors: expectErrors({ path: "/api/me", status: 401 }, { path: "/api/auth/local", status: 401 }),
    });

    test("a wrong password is rejected", async ({ page }) => {
      await page.goto("/login");
      await signIn(page, "not-the-password-at-all");
      await expect(page.getByText("Invalid email or password")).toBeVisible();
      await expect(page).toHaveURL(/\/login/);
    });
  });

  test.describe(() => {
    // Known bug #31: logging out clears the cache while the page is still mounted, so its
    // queries refetch with the ended session (401s). Narrow this back to /api/me once fixed.
    test.use({ expectedErrors: expectErrors({ path: /^\/api\//, status: 401 }) });

    test("logging out ends the session", async ({ page }) => {
      await page.goto("/login");
      await signIn(page);
      await expect(dashboard(page)).toBeVisible();

      await page.getByRole("button", { name: "Log out" }).click();
      await expect(page).toHaveURL(/\/login/);
      await expect(signInButton(page)).toBeVisible();

      // The server-side session is gone, not just the client's state.
      await page.goto("/accounts");
      await expect(page).toHaveURL(/\/login\?next=%2Faccounts$/);
    });
  });

  test.describe(() => {
    test.use({
      // The 401s: known bug #31, as above.
      expectedErrors: expectErrors({ path: /^\/api\//, status: 401 }, { path: "/api/auth/logout", status: 503 }),
    });

    // Regression: #27. A failed logout used to look like a successful one.
    test("a failed logout says so and keeps you signed in", async ({ page }) => {
      await page.goto("/login");
      await signIn(page);
      await expect(dashboard(page)).toBeVisible();

      await page.route("**/api/auth/logout", (route) =>
        route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"Unavailable"}' }),
      );
      await page.getByRole("button", { name: "Log out" }).click();
      await expect(page.getByText("Couldn't log out")).toBeVisible();
      await page.getByRole("button", { name: "Close" }).click();
      await expect(page.getByText("Couldn't log out")).toBeHidden();
      await expect(page).not.toHaveURL(/\/login/);
      await navigate(page, "Accounts");

      // Once the server answers again, logging out works.
      await page.unroute("**/api/auth/logout");
      await page.getByRole("button", { name: "Log out" }).click();
      await expect(page).toHaveURL(/\/login/);
    });
  });

  test.describe(() => {
    // Every request after the session ends is a 401.
    test.use({ expectedErrors: expectErrors({ path: /^\/api\//, status: 401 }) });

    // Regression: #24. A session that ended without a logout looped between the auth gate and
    // the login screen, requesting /api/me hundreds of times a second.
    test("an ended session goes to the login screen without a redirect loop", async ({ page, context }) => {
      await page.goto("/login");
      await signIn(page);
      await expect(dashboard(page)).toBeVisible();

      let meRequests = 0;
      page.on("request", (request) => {
        if (new URL(request.url()).pathname === "/api/me") meRequests += 1;
      });
      await context.clearCookies(); // the session ends behind the app's back
      // A page whose data isn't cached yet, so the app hears the 401.
      await page.getByRole("navigation").getByRole("link", { name: "Imports", exact: true }).click();

      await expect(signInButton(page)).toBeVisible();
      await expect(page).toHaveURL(/\/login/);
      const settled = meRequests;
      // Nothing to wait for: the test is that nothing happens. A loop would keep requesting.
      // eslint-disable-next-line playwright/no-wait-for-timeout
      await page.waitForTimeout(2_000);
      expect(meRequests - settled).toBeLessThanOrEqual(1);
      expect(meRequests).toBeLessThan(10);

      // Signing in again works.
      await signIn(page);
      await expect(page.getByRole("navigation")).toBeVisible();
      await expect(page).not.toHaveURL(/\/login/);
    });

    // Known bug #29: the login URL loses `next` when the session ends mid-use, so signing in
    // lands on the dashboard. When this starts passing, remove `test.fail` and close #29.
    // Limitation: as an expected failure it also "passes" if an earlier step breaks; the test
    // above covers those same steps, so such a break still fails the run.
    test("an ended session returns to the same page after signing in", async ({ page, context }) => {
      test.fail(true, "#29: the redirect after a mid-session 401 drops ?next=");
      await page.goto("/login");
      await signIn(page);
      await expect(dashboard(page)).toBeVisible();

      await context.clearCookies();
      await page.getByRole("navigation").getByRole("link", { name: "Imports", exact: true }).click();
      await expect(signInButton(page)).toBeVisible();
      await expect(page).toHaveURL(/\/login\?next=%2Fimports$/, { timeout: 3_000 });
    });
  });
});
