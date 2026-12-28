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

  test("logging out ends the session", async ({ page }) => {
    await page.goto("/login");
    await signIn(page);
    await navigate(page, "Accounts");

    // Regression: #31. Logging out used to refetch the open page's data with the ended session.
    const afterLogout: string[] = [];
    let loggedOut = false;
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (loggedOut && path.startsWith("/api/")) afterLogout.push(path);
      if (path === "/api/auth/logout") loggedOut = true;
    });
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(page).toHaveURL(/\/login$/);
    await expect(signInButton(page)).toBeVisible();

    // The server-side session is gone, not just the client's state.
    await page.goto("/accounts");
    await expect(page).toHaveURL(/\/login\?next=%2Faccounts$/);
    await expect(signInButton(page)).toBeVisible();
    // Checked last, so a delayed refetch is caught too. The reload asks for these two as well.
    expect(afterLogout.filter((path) => path !== "/api/me" && path !== "/api/auth/providers")).toEqual([]);
  });

  test.describe(() => {
    test.use({
      expectedErrors: expectErrors({ path: "/api/me", status: 401 }, { path: "/api/auth/logout", status: 503 }),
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

    // Regression: #29. The login URL lost `next` when the session ended mid-use, so signing in
    // landed on the dashboard.
    test("an ended session returns to the same page after signing in", async ({ page, context }) => {
      await page.goto("/login");
      await signIn(page);
      await expect(dashboard(page)).toBeVisible();

      await context.clearCookies();
      await page.getByRole("navigation").getByRole("link", { name: "Imports", exact: true }).click();
      await expect(signInButton(page)).toBeVisible();
      await expect(page).toHaveURL(/\/login\?next=%2Fimports$/);

      await signIn(page);
      await expect(page).toHaveURL(/\/imports$/);
      await expect(page.getByRole("heading", { name: "Imports", exact: true })).toBeVisible();
    });
  });
});
