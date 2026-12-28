import { AUTH_FILE } from "../support/env";
import { expect, expectErrors, signIn, test } from "../support/fixtures";

// Signed out, the app's first `GET /api/me` is a 401 that sends it to the login screen.
test.use({ expectedErrors: expectErrors({ path: "/api/me", status: 401 }) });

test("sign in as the demo admin", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);

  // The one-time notice covers the app until acknowledged; it is remembered on this device.
  await expect(page.getByRole("heading", { name: "fireplan is not financial advice" })).toBeVisible();
  await page.getByRole("button", { name: "I understand" }).click();

  await signIn(page);
  await expect(page.getByRole("heading", { name: "Dashboard", exact: true })).toBeVisible();

  await page.context().storageState({ path: AUTH_FILE });
});
