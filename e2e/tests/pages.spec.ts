import { expect, navigate, test } from "../support/fixtures";

test("every page opens from the sidebar", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Dashboard", exact: true })).toBeVisible();
  for (const label of ["Accounts", "Instruments", "Imports", "Planner", "Settings", "Dashboard"]) {
    await navigate(page, label);
    await expect(page.getByRole("navigation").getByRole("link", { name: label, exact: true })).toHaveAttribute(
      "aria-current",
      "page",
    );
  }
});

test("instruments lists the demo funds", async ({ page }) => {
  await page.goto("/instruments");
  await expect(page.getByRole("heading", { name: "Your instruments" })).toBeVisible();
  await expect(page.getByText("Vanguard FTSE All-World UCITS ETF (USD) Acc", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prices" })).toHaveCount(6);
});

test("settings shows the household and its people", async ({ page }) => {
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Settings", exact: true })).toBeVisible();
  await expect(page.getByText("Alex Example").first()).toBeVisible();
  await expect(page.getByText("Sam Example").first()).toBeVisible();
  await expect(page.getByText("demo@example.com").first()).toBeVisible();
});

test("an unknown address shows the not-found page", async ({ page }) => {
  await page.goto("/no-such-page");
  await expect(page.getByText("Page not found")).toBeVisible();
  await page.getByRole("link", { name: "Go to the dashboard" }).click();
  await expect(page.getByRole("heading", { name: "Dashboard", exact: true })).toBeVisible();
});
