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

test("the dashboard charts value over time and shows returns", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Value over time", exact: true })).toBeVisible();
  await expect(page.getByLabel("Value over time chart")).toBeVisible();
  await expect(page.getByText("Net contributions").first()).toBeVisible();

  const range = page.getByRole("radiogroup", { name: "Chart range" });
  await range.getByRole("radio", { name: "All" }).click();
  await expect(range.getByRole("radio", { name: "All" })).toBeChecked();
  await expect(page.getByLabel("Value over time chart")).toBeVisible();

  await expect(page.getByRole("heading", { name: "Returns", exact: true })).toBeVisible();
  for (const period of ["Year to date", "1 year", "Since start"]) {
    await expect(page.getByText(period, { exact: true })).toBeVisible();
  }
  // Rates are formatted percentages, not placeholders.
  await expect(page.getByText(/^[+-]\d+\.\d% a year$|^[+-]\d+\.\d%$/).first()).toBeVisible();
});

test("the selection narrows the dashboard to matching accounts", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText("All 8 accounts.", { exact: false })).toBeVisible();

  const owner = page.getByRole("toolbar", { name: "Owner" });
  await owner.getByRole("button", { name: "Sam Example", exact: true }).click();
  await expect(owner.getByRole("button", { name: "Sam Example", exact: true })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(page.getByText(/^\d of 8 accounts match\.$/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Sam ISA", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Alex ISA", exact: true })).toBeHidden();
  await expect(page.getByText("Since start", { exact: true })).toBeVisible();

  // Across groupings the choices combine: Sam has no SIPP, so nothing matches.
  await page.getByRole("toolbar", { name: "Wrapper" }).getByRole("button", { name: "SIPP", exact: true }).click();
  await expect(page.getByText("0 of 8 accounts match.")).toBeVisible();
  await expect(page.getByText("No accounts match the selection.").first()).toBeVisible();

  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await expect(page.getByText("All 8 accounts.", { exact: false })).toBeVisible();
  await expect(page.getByRole("link", { name: "Alex ISA", exact: true })).toBeVisible();
});

test("an account opens from the dashboard", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Alex SIPP", exact: true }).click();
  await expect(page).toHaveURL(/\/accounts\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Alex SIPP", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Holdings", exact: true })).toBeVisible();
});
