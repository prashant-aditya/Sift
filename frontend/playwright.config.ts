import { defineConfig, devices } from "@playwright/test";

/**
 * Two ways to run:
 * - default: starts `next dev` on :3100 in mock mode (no backend needed);
 *   the API URL points at a closed port so nothing reaches a real backend.
 * - `E2E_BASE_URL=http://localhost:3000 npm run e2e`: runs against a server
 *   you started yourself, e.g. `next dev` wired to the real backend.
 */
const MOCK_PORT = 3100;
const externalBaseUrl = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  timeout: 60_000,
  expect: { timeout: 10_000 },
  use: {
    ...devices["Desktop Chrome"],
    // Uses the installed Chrome; no Playwright browser download needed.
    channel: "chrome",
    baseURL: externalBaseUrl ?? `http://localhost:${MOCK_PORT}`,
    trace: "retain-on-failure",
  },
  webServer: externalBaseUrl
    ? undefined
    : {
        command: `npx next dev -p ${MOCK_PORT}`,
        url: `http://localhost:${MOCK_PORT}`,
        reuseExistingServer: true,
        timeout: 180_000,
        env: {
          NEXT_PUBLIC_USE_MOCK: "true",
          NEXT_PUBLIC_API_URL: "http://127.0.0.1:9",
          NEXT_PUBLIC_SUPABASE_URL: "",
          NEXT_PUBLIC_SUPABASE_ANON_KEY: "",
        },
      },
});
