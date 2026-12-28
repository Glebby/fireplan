import { defineConfig, devices } from "@playwright/test";

import { API_URL, APP_URL, AUTH_FILE } from "./support/env";

const CI = Boolean(process.env.CI);
const python = process.platform === "win32" ? "../.venv/Scripts/python.exe" : "../.venv/bin/python";

export default defineConfig({
  testDir: "./tests",
  // One shared database: specs run one at a time, in a fixed order, and each changes only its
  // own accounts.
  workers: 1,
  fullyParallel: false,
  forbidOnly: CI,
  retries: 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: CI ? [["github"], ["list"], ["html", { open: "never" }]] : [["list"], ["html", { open: "never" }]],
  use: {
    ...devices["Desktop Chrome"],
    baseURL: APP_URL,
    locale: "en-GB",
    timezoneId: "Europe/London",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [
    { name: "setup", testMatch: /.*\.setup\.ts/ },
    { name: "chromium", dependencies: ["setup"], use: { storageState: AUTH_FILE } },
  ],
  webServer: [
    {
      // Resets the e2e database and seeds the demo household on every start.
      command: `"${python}" server/run_api.py`,
      url: `${API_URL}/api/healthz`,
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: "pipe",
      stderr: "pipe",
    },
    {
      command: "node scripts/serve-app.mjs",
      url: APP_URL,
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
});
