import { readFile } from "node:fs/promises";

import { expect, expectErrors, test } from "../support/fixtures";

// The e2e household has the demo in it, so importing into it is refused.
test.use({ expectedErrors: expectErrors({ path: "/api/household/import", status: 409 }) });

test("an admin exports the household, and an import into a household with data is refused", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Export and import" })).toBeVisible();

  const downloading = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export household" }).click();
  const download = await downloading;
  expect(download.suggestedFilename()).toMatch(/^fireplan-household-\d{4}-\d{2}-\d{2}\.json$/);
  await expect(page.getByText(/^Downloaded fireplan-household-/)).toBeVisible();

  const content = await readFile(await download.path());
  const doc = JSON.parse(content.toString("utf-8")) as { format: string; format_version: number; accounts: unknown[] };
  expect(doc.format).toBe("fireplan-household");
  expect(doc.format_version).toBe(1);
  expect(doc.accounts.length).toBeGreaterThan(0);
  // Never any IBKR Flex token (settings.spec saves one).
  expect(content.toString("utf-8")).not.toContain("123456789012345678901234");

  await page.locator('input[type="file"]').setInputFiles({
    name: "export.json",
    mimeType: "application/json",
    buffer: content,
  });
  await expect(page.getByText("export.json", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await expect(page.getByText("This household already has data. Import into a new, empty household.")).toBeVisible();
});
