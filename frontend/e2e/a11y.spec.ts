import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, runResearch, waitForAnswer } from "./helpers";

/**
 * Day 29: axe-core on every page, in the light and dark themes, with the
 * WCAG 2.0/2.1 A and AA rules, including colour contrast (4.5:1 for normal
 * text, 3:1 for large text). Fails on any critical or serious issue.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock data");

// Reduced motion: every section is in place without scrolling to it.
test.use({ contextOptions: { reducedMotion: "reduce" } });

type Theme = "light" | "dark";

const PAGES: { name: string; path: string; signedIn?: boolean; ready: (page: Page) => Promise<void> }[] = [
  { name: "home", path: "/", ready: (p) => expect(p.locator("#hero-title")).toBeVisible() },
  { name: "sign in", path: "/auth/login", ready: (p) => expect(p.getByLabel("Email")).toBeVisible() },
  { name: "sign up", path: "/auth/signup", ready: (p) => expect(p.getByLabel("Email")).toBeVisible() },
  {
    name: "AI agents",
    path: "/agents",
    ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(),
  },
  {
    name: "library",
    path: "/library",
    signedIn: true,
    ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(),
  },
  {
    name: "session",
    path: "/session/s-001",
    signedIn: true,
    ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(),
  },
  {
    name: "knowledge graph",
    path: "/knowledge",
    signedIn: true,
    ready: (p) => expect(p.getByLabel(/Knowledge graph with/).first()).toBeVisible(),
  },
  {
    name: "dashboard",
    path: "/dashboard",
    signedIn: true,
    ready: (p) => expect(p.locator(".recharts-wrapper").first()).toBeVisible(),
  },
  {
    name: "settings",
    path: "/settings",
    signedIn: true,
    ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(),
  },
  {
    name: "schedules",
    path: "/settings/schedules",
    signedIn: true,
    ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(),
  },
];

async function useTheme(page: Page, theme: Theme) {
  await page.addInitScript((t) => window.localStorage.setItem("theme", t), theme);
}

/** Critical and serious violations, readable in the failure message. */
async function audit(page: Page) {
  // axe can't measure contrast over a canvas or a card's hover light, and would
  // skip that text. Without them it checks the text on the real page colours.
  await page.addStyleTag({
    content:
      "[data-cosmic] canvas { display: none !important } [data-spotlight]::before, [data-spotlight]::after { content: none !important }",
  });
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  // The contrast rule really ran (it is skipped when nothing can be checked).
  expect(results.passes.map((r) => r.id)).toContain("color-contrast");
  const minor = results.violations.filter((v) => v.impact !== "critical" && v.impact !== "serious");
  if (minor.length) console.log("minor:", minor.map((v) => `${v.id} (${v.nodes.length})`).join(", "));
  return results.violations
    .filter((v) => v.impact === "critical" || v.impact === "serious")
    .map((v) => ({
      rule: v.id,
      impact: v.impact,
      help: v.help,
      nodes: v.nodes.slice(0, 5).map((n) => `${n.target.join(" ")} — ${n.failureSummary?.split("\n")[1]?.trim()}`),
    }));
}

for (const theme of ["dark", "light"] as const) {
  test.describe(`${theme} theme`, () => {
    for (const { name, path, signedIn, ready } of PAGES) {
      test(`${name} has no serious accessibility issues`, async ({ page, context, baseURL }) => {
        await useTheme(page, theme);
        if (signedIn) await addSessionCookie(context, baseURL!);
        await page.goto(path);
        await ready(page);
        await expect(page.locator("html")).toHaveClass(new RegExp(`\\b${theme}\\b`));
        // Let entrance transitions finish so colours are final.
        await page.waitForTimeout(400);
        expect(await audit(page)).toEqual([]);
      });
    }

    test("a finished answer with its evidence has no serious issues", async ({ page }) => {
      await useTheme(page, theme);
      await page.goto("/");
      await runResearch(page, "How do large language models work?");
      await waitForAnswer(page, "Large Language Models");
      await expect(page.getByRole("button", { name: "New research" })).toBeEnabled({ timeout: 30_000 });
      await page.waitForTimeout(400);
      expect(await audit(page)).toEqual([]);
    });
  });
}
