import { expect, type BrowserContext, type Page } from "@playwright/test";

/**
 * Lets protected routes render: `src/proxy.ts` only checks that a Supabase
 * auth cookie exists. API calls still carry no token unless a test adds one.
 */
export async function addSessionCookie(context: BrowserContext, baseURL: string) {
  await context.addCookies([
    { name: "sb-e2e-auth-token", value: "e2e", url: baseURL },
  ]);
}

export async function runResearch(page: Page, query: string) {
  await page.getByLabel("Research query").fill(query);
  await page.getByRole("button", { name: "Research", exact: true }).click();
}

export async function waitForAnswer(page: Page, text: string) {
  await expect(
    page.getByRole("region", { name: "Research results" }),
  ).toContainText(text, { timeout: 30_000 });
}

/** Waits until a research run has finished streaming (the form is usable again). */
export async function waitForResearchDone(page: Page, timeout = 150_000) {
  await expect(page.getByRole("button", { name: "Research", exact: true })).toBeEnabled({ timeout });
  await expect(page.getByRole("region", { name: "Research results" })).toBeVisible();
}

export const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

/**
 * Real-backend runs: adds `Authorization: Bearer $E2E_API_TOKEN` to every API
 * call, standing in for a Supabase login. The token is an HS256 JWT with a
 * `sub` claim, signed with the backend's SUPABASE_JWT_SECRET.
 */
export async function signApiRequests(context: BrowserContext) {
  const token = process.env.E2E_API_TOKEN;
  if (!token) return;
  await context.route(`${API_URL}/**`, async (route) => {
    await route.continue({
      headers: { ...route.request().headers(), authorization: `Bearer ${token}` },
    });
  });
}

/** Collects failed API calls and CORS/network errors; a live run expects none. */
export function watchApiProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on("response", (res) => {
    if (res.url().startsWith(API_URL) && res.status() >= 400) {
      problems.push(`${res.status()} ${res.request().method()} ${res.url()}`);
    }
  });
  page.on("requestfailed", (req) => {
    if (req.url().startsWith(API_URL)) problems.push(`failed ${req.url()}: ${req.failure()?.errorText}`);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error" && /CORS|Failed to fetch/i.test(msg.text())) problems.push(msg.text());
  });
  return problems;
}
