// Builds the web app for the e2e tests into `e2e/.app/`, pointed at the e2e API.
// Same `expo export` as `build:web`, only with a different API origin and output directory.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const apiPort = Number(process.env.FIREPLAN_E2E_API_PORT ?? 8010);
const outDir = fileURLToPath(new URL("../.app", import.meta.url));

const result = spawnSync(
  "pnpm",
  ["--filter", "@fireplan/mobile", "exec", "expo", "export", "--platform", "web", "--clear", "--output-dir", outDir],
  {
    stdio: "inherit",
    shell: process.platform === "win32",
    env: { ...process.env, EXPO_PUBLIC_API_URL: `http://127.0.0.1:${apiPort}` },
  },
);
process.exit(result.status ?? 1);
