import { expect, test } from "@playwright/test";
import { addSessionCookie, signApiRequests } from "./helpers";

/**
 * Phase 2 exit: the app shell. Signed out there is only the header; signed in
 * there is also a 240 px session rail that collapses and expands (the design
 * spec sets the rail at 220–260 px).
 * The signed-in half needs a real sign-in (E2E_BASE_URL + E2E_API_TOKEN).
 */

test("signed out: header only, no session sidebar, no session requests", async ({ page }) => {
  const sessionCalls: string[] = [];
  page.on("request", (req) => {
    if (/\/api\/v1\/sessions(\?|$)/.test(req.url())) sessionCalls.push(req.url());
  });

  await page.goto("/");
  await expect(page.getByRole("banner")).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Session sidebar" })).toHaveCount(0);
  await page.waitForLoadState("networkidle");
  expect(sessionCalls).toEqual([]);
});

test.describe("signed in", () => {
  test.skip(
    !process.env.E2E_BASE_URL || !process.env.E2E_API_TOKEN,
    "needs a real sign-in (E2E_BASE_URL + E2E_API_TOKEN)",
  );

  test.beforeEach(async ({ context, baseURL }) => {
    await addSessionCookie(context, baseURL!);
    await signApiRequests(context);
  });

  // On "/" too: the landing page used to draw its own nav over the sidebar.
  for (const path of ["/", "/dashboard"]) {
    test(`shows a 240 px sidebar that collapses and expands on ${path}`, async ({ page }) => {
      await page.setViewportSize({ width: 1280, height: 800 });
      await page.goto(path);

      await expect(page.getByRole("complementary", { name: "Session sidebar" })).toBeVisible();
      // By element: once collapsed it is inert, so it leaves the accessibility tree.
      const sidebar = page.locator('aside[aria-label="Session sidebar"]');
      const width = async () => (await sidebar.boundingBox())?.width ?? 0;
      await expect.poll(width).toBe(240);
      await expect(sidebar.getByRole("link").first()).toBeVisible();

      await page.getByRole("button", { name: "Collapse sidebar" }).click();
      await expect.poll(width).toBe(0);
      await expect(sidebar).toHaveAttribute("inert");
      // Hidden links can't take keyboard focus.
      const hiddenLink = sidebar.locator("a").first();
      await hiddenLink.evaluate((el) => (el as HTMLElement).focus());
      await expect(hiddenLink).not.toBeFocused();

      await page.getByRole("button", { name: "Expand sidebar" }).click();
      await expect.poll(width).toBe(240);
      await expect(sidebar).not.toHaveAttribute("inert");
    });
  }

  test("hides the sidebar on small screens behind the menu button", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await expect(page.getByRole("complementary", { name: "Session sidebar" })).toBeHidden();
    await expect(page.getByRole("button", { name: "Open menu" })).toBeVisible();
  });
});
