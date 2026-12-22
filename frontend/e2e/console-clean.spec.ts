import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, signApiRequests } from "./helpers";

/**
 * Every page, signed in, loads and navigates without React or runtime
 * warnings in the console. Covers the next-themes "Encountered a script tag"
 * warning seen in M2, hydration mismatches and missing keys.
 * Runs in mock mode and, with `E2E_BASE_URL` + `E2E_API_TOKEN`, live.
 */

const PAGES = ["/", "/agents", "/library", "/knowledge", "/dashboard", "/settings", "/settings/schedules"];

// Network failures belong to other specs (and to mock mode's unreachable API).
const IGNORED = [/Failed to load resource/i, /net::ERR_/i, /Download the React DevTools/i];

function watchConsole(page: Page): string[] {
  const problems: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() !== "error" && msg.type() !== "warning") return;
    const text = msg.text();
    if (IGNORED.some((re) => re.test(text))) return;
    problems.push(`${msg.type()} on ${new URL(page.url()).pathname}: ${text.slice(0, 300)}`);
  });
  page.on("pageerror", (err) => problems.push(`page error: ${err.message.slice(0, 300)}`));
  return problems;
}

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("pages load without console warnings", async ({ page }) => {
  test.setTimeout(180_000);
  const problems = watchConsole(page);
  for (const path of PAGES) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
  }
  expect(problems).toEqual([]);
});

test("client-side navigation and theme changes stay quiet", async ({ page }) => {
  // The rail's links only appear for a real sign-in.
  test.skip(
    !process.env.E2E_BASE_URL || !process.env.E2E_API_TOKEN,
    "needs a real sign-in (E2E_BASE_URL + E2E_API_TOKEN)",
  );
  test.setTimeout(180_000);
  const problems = watchConsole(page);
  await page.goto("/");
  for (const path of ["/agents", "/library", "/knowledge", "/dashboard", "/settings", "/"]) {
    await page.locator(`a[href="${path}"]:visible`).first().click();
    await expect(page).toHaveURL((url) => url.pathname === path);
    await page.waitForLoadState("networkidle");
  }
  await page.goto("/settings");
  await page.getByRole("radio", { name: /light/i }).first().click();
  await expect(page.locator("html")).toHaveClass(/\blight\b/);
  await page.getByRole("radio", { name: /dark/i }).first().click();
  await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  expect(problems).toEqual([]);
});
