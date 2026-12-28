import { expect, test } from "../support/fixtures";

const DEMO_ACCOUNTS = [
  "Alex ISA",
  "Sam ISA",
  "Alex SIPP",
  "Alex workplace pension",
  "Sam workplace pension",
  "Joint GIA",
  "Premium savings",
  "Home",
];

test("the dashboard shows the household's portfolio", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Dashboard", exact: true })).toBeVisible();
  await expect(page.getByText("Demo household (fictional)").first()).toBeVisible();

  await expect(page.getByText("Total (GBP)")).toBeVisible();
  // The demo's valuations are calculated when it is seeded: a total in pounds, not a placeholder.
  await expect(page.getByText(/^£\d{1,3}(,\d{3})+\.\d{2}$/).first()).toBeVisible();

  for (const name of DEMO_ACCOUNTS) {
    await expect(page.getByRole("link", { name, exact: true })).toBeVisible();
  }

  // No worker runs in the e2e tests.
  await expect(page.getByText("No jobs have run yet. Is the worker running?")).toBeVisible();
});

test("an account opens from the dashboard", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Alex SIPP", exact: true }).click();
  await expect(page).toHaveURL(/\/accounts\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Alex SIPP", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Holdings", exact: true })).toBeVisible();
});
