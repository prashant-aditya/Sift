import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import {
  addSessionCookie,
  runResearch,
  signApiRequests,
  waitForAnswer,
  waitForResearchDone,
} from "./helpers";

/**
 * Day 30: a screenshot of every main view, in the dark and light themes, saved
 * to docs/screenshots/ (1440 × 900). Run on purpose, not with the suite:
 *
 *   SCREENSHOTS=1 npx playwright test screenshots                 # mock data
 *   SCREENSHOTS=1 E2E_BASE_URL=… E2E_API_TOKEN=… npx playwright test screenshots
 *                                       # signed in: the sidebar with history
 *
 * Mock mode has no signed-in user, so the sidebar shot needs a live run.
 * Reduced motion keeps every shot still (the graph is laid out before it draws).
 */
test.skip(!process.env.SCREENSHOTS, "set SCREENSHOTS=1 to refresh docs/screenshots");

const OUT = join(__dirname, "..", "docs", "screenshots");
const THEMES = ["dark", "light"] as const;
type Theme = (typeof THEMES)[number];
const live = !!process.env.E2E_BASE_URL;

test.use({
  viewport: { width: 1440, height: 900 },
  contextOptions: { reducedMotion: "reduce" },
});

test.beforeAll(() => mkdirSync(OUT, { recursive: true }));

async function useTheme(page: Page, theme: Theme) {
  await page.addInitScript((t) => window.localStorage.setItem("theme", t), theme);
}

async function shoot(page: Page, name: string, theme: Theme) {
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({
    path: join(OUT, `${name}-${theme}.png`),
    animations: "disabled",
    // The Next.js dev badge (bottom left under `next dev`) would cover the account menu.
    style: "nextjs-portal { display: none !important; }",
  });
}

for (const theme of THEMES) {
  test.describe(`${theme} theme, mock data`, () => {
    test.skip(live, "uses the mock data");

    test.beforeEach(async ({ page }) => {
      await useTheme(page, theme);
    });

    test("landing", async ({ page }) => {
      await page.goto("/");
      await expect(page.locator("#hero-title")).toBeVisible();
      await shoot(page, "01-landing", theme);
    });

    test("research: streaming, then complete with its evidence", async ({ page }) => {
      await page.goto("/");
      // The mock answer is about large language models.
      await runResearch(page, "How do large language models work?");
      // Mid-run: the answer is streaming and the sources report in.
      const answer = page.getByRole("region", { name: "Research results" });
      await expect(answer).toContainText("Large Language Models", { timeout: 20_000 });
      await expect(page.getByRole("button", { name: "New research" })).toBeDisabled();
      await shoot(page, "02-research-streaming", theme);

      await waitForResearchDone(page, 30_000);
      await expect(page.getByRole("complementary", { name: /Evidence/ }).first()).toBeVisible();
      await shoot(page, "03-research-complete", theme);
    });

    test("agent reasoning (Deep research)", async ({ page }) => {
      await page.goto("/");
      await page.getByRole("radiogroup", { name: "Research depth" }).getByRole("radio", { name: "Deep" }).click();
      await runResearch(page, "Transformers vs RNNs for machine translation");
      const panel = page.getByRole("region", { name: "Agent reasoning" });
      await panel.getByRole("switch", { name: "Show agent reasoning" }).click();
      await waitForAnswer(page, "Large Language Models");
      await waitForResearchDone(page, 30_000);
      // The panel at the top of the page, its step list back at the first step
      // (it follows the newest step while the run streams).
      await panel.evaluate((el) => {
        el.scrollIntoView({ block: "start" });
        document.getElementById("main")?.scrollBy(0, -24);
        const list = el.querySelector<HTMLElement>("[data-slot=scroll-area-viewport]");
        if (list) list.scrollTop = 0;
      });
      await shoot(page, "04-agent-reasoning", theme);
    });

    test.describe("signed in", () => {
      test.beforeEach(async ({ context, baseURL }) => {
        await addSessionCookie(context, baseURL!);
      });

      test("knowledge graph and an entity", async ({ page }) => {
        await page.goto("/knowledge");
        await expect(page.getByTestId("knowledge-graph")).toHaveAttribute("data-graph-ready", "true");
        await shoot(page, "05-knowledge-graph", theme);

        // The most mentioned entity holds the graph's one tab stop.
        await page.locator('[data-renderer="svg"] circle[tabindex="0"]').click();
        await expect(page.getByRole("dialog")).toBeVisible();
        await shoot(page, "06-entity-detail", theme);
      });

      test("dashboard", async ({ page }) => {
        await page.goto("/dashboard");
        await expect(page.locator(".recharts-wrapper")).toHaveCount(2);
        await expect(page.getByRole("region", { name: "Suggested research" }).getByRole("listitem")).toHaveCount(4);
        await shoot(page, "07-dashboard", theme);
      });
    });

    test("AI agents", async ({ page }) => {
      await page.goto("/agents");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await shoot(page, "10-agents", theme);
    });

    test("sign in and sign up", async ({ page }) => {
      await page.goto("/auth/login");
      await expect(page.getByLabel("Email")).toBeVisible();
      await shoot(page, "09-sign-in", theme);
      await page.goto("/auth/signup");
      await expect(page.getByLabel("Email")).toBeVisible();
      await shoot(page, "09-sign-up", theme);
    });
  });

  test.describe(`${theme} theme, signed in to a real backend`, () => {
    test.skip(!live || !process.env.E2E_API_TOKEN, "needs E2E_BASE_URL and E2E_API_TOKEN");

    test("session sidebar with history", async ({ page, context, baseURL }) => {
      await useTheme(page, theme);
      await addSessionCookie(context, baseURL!);
      await signApiRequests(context);
      await page.goto("/library");
      const sidebar = page.getByRole("complementary", { name: "Session sidebar" });
      await expect(sidebar).toBeVisible();
      await expect(sidebar.getByRole("link").filter({ hasText: /\w/ }).nth(5)).toBeVisible();
      await shoot(page, "08-session-sidebar", theme);
    });
  });
}
