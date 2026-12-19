import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, signApiRequests } from "./helpers";

/**
 * One font system on every page (M4.5): Syne for text, Syne Mono for code,
 * Cormorant Garamond for display headings. Fonts are loaded once in
 * `app/layout.tsx`; no page sets its own family.
 */

const live = Boolean(process.env.E2E_BASE_URL);

const PAGES = [
  "/",
  "/knowledge",
  "/dashboard",
  "/settings",
  "/settings/schedules",
  "/auth/login",
  "/auth/signup",
];

async function family(page: Page, selector: string): Promise<string> {
  return page.locator(selector).first().evaluate((el) => getComputedStyle(el).fontFamily);
}

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

for (const path of PAGES) {
  test(`text on ${path} uses Syne`, async ({ page }) => {
    // "load" waits for the stylesheets; before them every page is Times New Roman.
    await page.goto(path, { waitUntil: "load" });
    for (const selector of ["body", "header", "main"]) {
      await expect
        .poll(() => family(page, selector), { message: `${selector} on ${path}` })
        .toMatch(/^"?Syne"?,/);
    }
    // Real text inside the page, not only the containers.
    const text = page.locator("main :is(h1, h2, p, label, button)").first();
    await expect(text).toBeVisible();
    expect(await text.evaluate((el) => getComputedStyle(el).fontFamily)).toMatch(/Syne|Cormorant/);
  });
}

test("code uses Syne Mono and display headings use Cormorant Garamond", async ({ page }) => {
  test.skip(live, "uses mock pages with known content");
  await page.goto("/settings/schedules", { waitUntil: "load" });
  await expect.poll(() => family(page, "main .font-mono")).toMatch(/^"?Syne Mono"?,/);

  await page.goto("/", { waitUntil: "load" });
  await expect.poll(() => family(page, "h1")).toMatch(/Cormorant Garamond/);
});
