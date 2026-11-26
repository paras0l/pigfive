import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./apps/web/e2e",
  testMatch: "**/*.smoke.ts",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: process.env.PIGFIVE_E2E_BASE_URL ?? "http://127.0.0.1:3106",
    trace: "retain-on-failure",
  },
});
