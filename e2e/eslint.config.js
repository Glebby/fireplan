import { defineConfig } from "eslint/config";
import playwright from "eslint-plugin-playwright";
import tseslint from "typescript-eslint";

export default defineConfig([
  { ignores: [".app/", "playwright-report/", "test-results/", ".auth/"] },
  ...tseslint.configs.recommended,
  { files: ["tests/**/*.ts"], ...playwright.configs["flat/recommended"] },
]);
