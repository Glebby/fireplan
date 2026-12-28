import { fileURLToPath } from "node:url";

import { expect, navigate, test } from "../support/fixtures";

const CSV = fileURLToPath(new URL("../fixtures/generic-export.csv", import.meta.url));

test("a CSV import previews, commits and undoes", async ({ page }) => {
  await page.goto("/imports");
  await expect(page.getByText("No imports yet.")).toBeVisible();

  await page.getByLabel("Into account").selectOption({ label: "Joint GIA" });
  await page.locator('input[type="file"]').setInputFiles(CSV);
  await expect(page.getByText("generic-export.csv")).toBeVisible();
  await page.getByRole("button", { name: "Upload and preview" }).click();

  // Preview: the fund is matched by ISIN to the demo's instrument; nothing is in the ledger yet.
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "generic-export.csv", exact: true })).toBeVisible();
  await expect(page.getByText("Import into Joint GIA")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Mapped instruments" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "All (3)" })).toBeVisible();
  await expect(page.getByRole("radio", { name: "New (3)" })).toBeVisible();

  await page.getByRole("button", { name: "Commit 3 transactions" }).click();
  await expect(page.getByText("Added 3 transactions")).toBeVisible();
  await expect(page.getByRole("button", { name: "Undo this import" })).toBeVisible();

  // The rows are in the account, marked as imported.
  await navigate(page, "Accounts");
  await page.getByRole("button", { name: "Open Joint GIA" }).click();
  await expect(page.getByRole("heading", { name: "Joint GIA", exact: true })).toBeVisible();
  await expect(page.getByText("Imported")).toHaveCount(3);

  // Undo from the history.
  await navigate(page, "Imports");
  await expect(page.getByText(/Joint GIA · .* · 3 new, 0 duplicates/)).toBeVisible();
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await page.getByRole("button", { name: "Undo this import" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Undo import" }).click();
  await expect(page.getByRole("button", { name: "Commit 3 transactions" })).toBeVisible();

  await navigate(page, "Accounts");
  await page.getByRole("button", { name: "Open Joint GIA" }).click();
  await expect(page.getByRole("heading", { name: "Transactions", exact: true })).toBeVisible();
  await expect(page.getByText("Imported")).toHaveCount(0);
});
