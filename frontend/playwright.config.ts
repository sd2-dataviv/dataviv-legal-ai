// Browser smoke test (gap C25): `npm run test:e2e` against a RUNNING server with development identities
// (DATAVIV_ENV=dev, no platform sign-in) and the seeded firm (scripts/seed_dev.py).
//
//   DV_E2E_BASE_URL   the console, default http://127.0.0.1:8010/ui/ (the built console served by the API)
//
// Locally it drives the installed Microsoft Edge (no browser download). In CI it runs inside the official
// Playwright image, which has its own Chromium.
import { defineConfig } from "@playwright/test";

const env = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env ?? {};
const ci = !!env.CI;

export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  retries: ci ? 1 : 0,
  reporter: ci ? [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]] : "list",
  use: {
    baseURL: env.DV_E2E_BASE_URL ?? "http://127.0.0.1:8010/ui/",
    channel: ci ? undefined : "msedge",
    headless: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
