import type { Page } from "@playwright/test";

import { expect, navigate, test } from "../support/fixtures";

async function openAccount(page: Page, name: string): Promise<void> {
  await page.goto("/");
  await navigate(page, "Accounts");
  await page.getByRole("button", { name: `Open ${name}` }).click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
}

test("the accounts list shows every demo account", async ({ page }) => {
  await page.goto("/accounts");
  await expect(page.getByRole("heading", { name: "Your accounts" })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Open / })).toHaveCount(8);
  await expect(page.getByText("Not in planner")).toHaveCount(1); // the home
});

test("adding and deleting a transaction updates the account", async ({ page }) => {
  await openAccount(page, "Alex ISA");
  const total = page.getByText(/^Total: /);
  await expect(total).toBeVisible();
  const before = await total.textContent();

  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByLabel("Type").selectOption({ label: "Deposit" });
  await page.getByLabel("Amount paid in").fill("1234.56");
  await page.getByLabel("Note (optional)").fill("e2e deposit");
  await page.getByRole("button", { name: "Add transaction" }).click();

  // Newest first: today's deposit is at the top.
  await expect(page.getByText("e2e deposit")).toBeVisible();
  await expect(page.getByText("£1,234.56")).toBeVisible();
  await expect(page.getByRole("button", { name: "Add transaction" })).toBeHidden();
  await expect(total).not.toHaveText(before ?? "");

  const row = page.getByText("e2e deposit").locator("xpath=ancestor::*[.//*[@role='button' and .//text()='Delete']][1]");
  await row.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("Delete this transaction?")).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText("e2e deposit")).toBeHidden();
  await expect(total).toHaveText(before ?? "");
});

test("a manual account takes a valuation", async ({ page }) => {
  await openAccount(page, "Premium savings");
  await expect(page.getByRole("heading", { name: "Valuations", exact: true })).toBeVisible();

  await page.getByLabel("Value (GBP)").fill("31415.92");
  await page.getByLabel("Note (optional)").fill("e2e valuation");
  await page.getByRole("button", { name: "Save valuation" }).click();
  await expect(page.getByText("e2e valuation")).toBeVisible();
  await expect(page.getByText("£31,415.92").first()).toBeVisible();
});
