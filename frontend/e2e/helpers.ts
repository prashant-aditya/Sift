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
