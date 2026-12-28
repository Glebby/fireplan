import { expect, test } from "../support/fixtures";

test("the planner solves both questions for the demo household", async ({ page }) => {
  // The first solve may wait for the planner kernel to compile (~20 s on a cold cache).
  test.slow();
  await page.goto("/planner");
  await expect(page.getByRole("heading", { name: "Planner", exact: true })).toBeVisible();

  await expect(page.getByText("You can spend")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/^£[\d,]+\/month$/).first()).toBeVisible();
  await expect(page.getByText(/^[\d,]+ simulated paths · \d+ ms$/)).toBeVisible({ timeout: 30_000 });

  await page.getByRole("radio", { name: "When can I retire?" }).click();
  await expect(page.getByRole("radio", { name: "When can I retire?" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByText(/^(You can retire at|Not sustainable)$/)).toBeVisible({ timeout: 60_000 });
});
