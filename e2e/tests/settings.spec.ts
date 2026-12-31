import { expect, expectErrors, test } from "../support/fixtures";

const PROVIDER = "E2E Interactive Brokers";

test.describe("IBKR Flex sync", () => {
  // The e2e API is offline, so asking IBKR fails.
  test.use({
    expectedErrors: expectErrors({ path: /^\/api\/providers\/[0-9a-f-]{36}\/credentials\/test$/, status: 409 }),
  });

  test("an admin sets up, tests, starts and turns off the sync", async ({ page }) => {
    await page.goto("/settings");
    await page.getByRole("button", { name: "Add provider" }).click();
    await page.getByPlaceholder("e.g. your pension provider").fill(PROVIDER);
    await page.getByLabel("Integration").selectOption({ label: "Interactive Brokers" });
    await page.getByRole("button", { name: "Add provider" }).click();
    await expect(page.getByText(/^Flex Web Service: not set up\./)).toBeVisible();

    await page.getByRole("button", { name: `Set up sync for ${PROVIDER}` }).click();
    await page.getByLabel("Flex token", { exact: true }).fill("not a token");
    await page.getByLabel("Query ID").fill("123456");
    await page.getByRole("button", { name: "Save token" }).click();
    await expect(page.getByText("Paste the token IBKR generated.")).toBeVisible();
    await page.getByLabel("Flex token", { exact: true }).fill("123456789012345678901234");
    await page.getByRole("button", { name: "Save token" }).click();
    await expect(page.getByText("Sync on")).toBeVisible();
    await expect(page.getByLabel("Flex token", { exact: true })).toBeHidden();

    await page.getByRole("button", { name: `Test the Flex token for ${PROVIDER}` }).click();
    await expect(page.getByText("Couldn't reach IBKR's Flex Web Service; try again later.")).toBeVisible();

    await page.getByRole("button", { name: `Sync ${PROVIDER} now` }).click();
    await expect(page.getByText(/^Sync started\./)).toBeVisible();

    await page.getByRole("button", { name: `Turn off sync for ${PROVIDER}` }).click();
    const dialog = page.getByRole("alertdialog", { name: `Turn off the sync for ${PROVIDER}?` });
    await dialog.getByRole("button", { name: "Turn off" }).click();
    await expect(dialog).toBeHidden();
    await expect(page.getByText(/^Flex Web Service: not set up\./)).toBeVisible();
    await expect(page.getByText("Sync on")).toBeHidden();
  });
});
