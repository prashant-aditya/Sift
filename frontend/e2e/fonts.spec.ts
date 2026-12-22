import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, signApiRequests } from "./helpers";

/**
 * One font system on every page (M4.5, design spec): Inter for text,
 * JetBrains Mono for domains, ids and code, Playfair Display for editorial
 * headings. Fonts are loaded once in `app/layout.tsx`; no page sets its own
 * family.
 */

const live = Boolean(process.env.E2E_BASE_URL);

const PAGES = [
  "/",
  "/agents",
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
  test(`text on ${path} uses Inter`, async ({ page }) => {
    // "load" waits for the stylesheets; before them every page is Times New Roman.
    await page.goto(path, { waitUntil: "load" });
    // Sign in and sign up have their own layout, without the app header.
    const containers = path.startsWith("/auth/") ? ["body", "main"] : ["body", "header", "main"];
    for (const selector of containers) {
      await expect
        .poll(() => family(page, selector), { message: `${selector} on ${path}` })
        .toMatch(/^"?Inter"?,/);
    }
    // Real text inside the page, not only the containers.
    const text = page.locator("main :is(h1, h2, p, label, button)").first();
    await expect(text).toBeVisible();
    expect(await text.evaluate((el) => getComputedStyle(el).fontFamily)).toMatch(/Inter|Playfair Display|JetBrains Mono/);
  });
}

test("code uses JetBrains Mono and display headings use Playfair Display", async ({ page }) => {
  test.skip(live, "uses mock pages with known content");
  await page.goto("/settings/schedules", { waitUntil: "load" });
  await expect.poll(() => family(page, "main .font-mono")).toMatch(/^"?JetBrains Mono"?,/);

  await page.goto("/", { waitUntil: "load" });
  await expect.poll(() => family(page, "h1")).toMatch(/Playfair Display/);
});
