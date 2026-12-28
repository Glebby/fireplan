import type { Page } from "@playwright/test";

import { expect, navigate, test } from "../support/fixtures";

/** dd/mm/yyyy, `days` before today: inside the demo's history (it starts three years back). */
function daysAgo(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return `${String(d.getDate()).padStart(2, "0")}/${String(d.getMonth() + 1).padStart(2, "0")}/${d.getFullYear()}`;
}

/**
 * A fictional generic broker export. Duplicates are detected by Reference, so each run's
 * references carry its own token: a rerun against the same database (UI mode, `--repeat-each`,
 * even after a run that failed before undoing) imports new rows rather than duplicates.
 */
function exportCsv(token: string): string {
  return [
    "Date,Type,ISIN,Name,Quantity,Price,Amount,Currency,Reference,Description",
    `${daysAgo(40)},Deposit,,,,,1000.00,GBP,${token}-1,e2e deposit ${token}`,
    `${daysAgo(39)},Buy,IE00BK5BQT80,Vanguard FTSE All-World,5,105.20,526.00,GBP,${token}-2,`,
    `${daysAgo(10)},Interest,,,,,4.12,GBP,${token}-3,`,
    "",
  ].join("\n");
}

/** The history row of `filename` (the innermost element holding both it and its Open button). */
function historyRow(page: Page, filename: string) {
  return page
    .locator("div")
    .filter({ has: page.getByText(filename, { exact: true }) })
    .filter({ has: page.getByRole("button", { name: "Open", exact: true }) })
    .last();
}

test("a CSV import previews, commits and undoes", async ({ page }) => {
  const token = `E2E${Date.now()}`;
  const filename = `e2e-export-${token}.csv`;
  const deposit = `e2e deposit ${token}`; // its note in the account

  await page.goto("/imports");
  await expect(page.getByRole("heading", { name: "History" })).toBeVisible();

  await page.getByLabel("Into account").selectOption({ label: "Joint GIA" });
  await page.locator('input[type="file"]').setInputFiles({
    name: filename,
    mimeType: "text/csv",
    buffer: Buffer.from(exportCsv(token)),
  });
  await expect(page.getByText(filename)).toBeVisible();
  await page.getByRole("button", { name: "Upload and preview" }).click();

  // Preview: the fund is matched by ISIN to the demo's instrument; nothing is in the ledger yet.
  await expect(page).toHaveURL(/\/imports\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: filename, exact: true })).toBeVisible();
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
  await expect(page.getByText(deposit)).toBeVisible();
  await expect(page.getByText("Imported").first()).toBeVisible();

  // Undo from the history.
  await navigate(page, "Imports");
  const row = historyRow(page, filename);
  await expect(row.getByText(/Joint GIA · .* · 3 new, 0 duplicates/)).toBeVisible();
  await row.getByRole("button", { name: "Open", exact: true }).click();
  await expect(page.getByRole("heading", { name: filename, exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Undo this import" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Undo import" }).click();
  await expect(page.getByRole("button", { name: "Commit 3 transactions" })).toBeVisible();

  await navigate(page, "Accounts");
  await page.getByRole("button", { name: "Open Joint GIA" }).click();
  await expect(page.getByRole("heading", { name: "Transactions", exact: true })).toBeVisible();
  await expect(page.getByText(deposit)).toHaveCount(0);
});
