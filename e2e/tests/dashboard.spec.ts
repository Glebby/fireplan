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

  // The Accounts table comes first; manual accounts are also linked from Holdings further down.
  for (const name of DEMO_ACCOUNTS) {
    await expect(page.getByRole("link", { name, exact: true }).first()).toBeVisible();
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

test("the allocation splits the portfolio different ways", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Allocation", exact: true })).toBeVisible();
  await expect(page.getByLabel("Allocation chart")).toBeVisible();
  // Asset classes by default; workplace pensions aren't broken down.
  await expect(page.getByLabel(/^Global equity \(developed\): \d+\.\d%$/)).toBeVisible();
  await expect(page.getByLabel(/^Not broken down: \d+\.\d%$/)).toBeVisible();
  // The home is left out until asked for.
  await expect(page.getByText(/^Leaves out £[\d,]+ of property\.$/)).toBeVisible();
  await expect(page.getByLabel(/^Property: /)).toHaveCount(0);
  await page.getByRole("checkbox", { name: "Include property" }).click();
  await expect(page.getByLabel(/^Property: \d+\.\d%$/)).toBeVisible();

  const splitBy = page.getByRole("radiogroup", { name: "Split by" });
  await splitBy.getByRole("radio", { name: "Owner" }).click();
  await expect(page.getByLabel(/^Joint: \d+\.\d%$/)).toBeVisible();
  await expect(page.getByLabel(/^Sam Example: \d+\.\d%$/)).toBeVisible();
  await splitBy.getByRole("radio", { name: "Wrapper" }).click();
  await expect(page.getByLabel(/^SIPP: \d+\.\d%$/)).toBeVisible();
});

test("the income chart shows dividends and interest by month", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Income", exact: true })).toBeVisible();
  await expect(page.getByLabel("Income by month chart")).toBeVisible();
  // The demo pays a dividend every quarter and interest in December.
  await expect(page.getByText("Last 12 months", { exact: true })).toBeVisible();
  const months = page.getByRole("toolbar", { name: "Month" });
  await expect(months.getByRole("button")).toHaveCount(13);

  // The last full December is always last year's (in December, this month isn't full yet).
  const year = new Date().getFullYear() - 1;
  const december = months.getByRole("button", { name: `Dec ${year}`, exact: true });
  await december.click();
  await expect(december).toHaveAttribute("aria-pressed", "true");
  await expect(
    page.getByText(new RegExp(`^Dec ${year}: dividends £[\\d,.]+, interest £18\\.40, total £[\\d,.]+\\.$`)),
  ).toBeVisible();

  // Narrowed to an account without income, the months are empty.
  await page.getByRole("toolbar", { name: "Accounts" }).getByRole("button", { name: "Alex ISA", exact: true }).click();
  await expect(page.getByText("No dividends or interest in the last 12 months.")).toBeVisible();
});

test("holdings are merged across accounts", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Holdings", exact: true })).toBeVisible();
  await expect(page.getByText("Vanguard FTSE All-World UCITS ETF (USD) Acc", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/^Cash \(GBP\)$/)).toBeVisible();
  // Manual accounts are listed with their latest valuation and link to the account.
  await expect(page.getByRole("link", { name: "Alex workplace pension", exact: true })).toHaveCount(2); // also in Accounts
  await expect(page.getByText("Book cost", { exact: true })).toBeVisible();

  // The selection narrows the holdings too.
  await page.getByRole("toolbar", { name: "Accounts" }).getByRole("button", { name: "Home", exact: true }).click();
  await expect(page.getByText(/^Property · valued /)).toBeVisible();
  await expect(page.getByText(/^Cash \(GBP\)$/)).toBeHidden();
});

test("an account opens from the dashboard", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "Alex SIPP", exact: true }).click();
  await expect(page).toHaveURL(/\/accounts\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: "Alex SIPP", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Holdings", exact: true })).toBeVisible();
});
