import { gzipSync } from "node:zlib";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { addSessionCookie, runResearch, waitForAnswer } from "./helpers";

/**
 * Day 28: heavy libraries load only where they're needed, and (against a
 * production build) the initial JavaScript and dashboard load stay in budget.
 *
 * Production checks run with E2E_PROD=1 against `next start`, for example:
 *   next build (mock env) && next start -p 3100, then E2E_PROD=1 npx playwright test performance
 * (the config reuses a server already on :3100). Results: docs/performance.md.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock data");

const PROD = !!process.env.E2E_PROD;

// Strings that appear only in each library's code (property names and class
// names survive minification).
const MARKERS = {
  d3: "velocityDecay",
  recharts: "recharts-wrapper",
  markdown: "micromark",
} as const;
type Library = keyof typeof MARKERS;

/** No route prefetching: only what the page itself loads is counted. */
async function blockPrefetch(context: BrowserContext) {
  await context.route("**/*", (route) => {
    const headers = route.request().headers();
    return headers["next-router-prefetch"] || headers["next-router-segment-prefetch"]
      ? route.abort()
      : route.continue();
  });
}

/** Records the libraries found in every script the page loads. */
function watchLibraries(page: Page): () => Promise<Set<Library>> {
  const bodies: Promise<string>[] = [];
  page.on("response", (response) => {
    if (response.request().resourceType() === "script") {
      bodies.push(response.text().catch(() => ""));
    }
  });
  return async () => {
    const found = new Set<Library>();
    for (const body of await Promise.all(bodies)) {
      for (const [name, marker] of Object.entries(MARKERS)) {
        if (body.includes(marker)) found.add(name as Library);
      }
    }
    return found;
  };
}

const PAGES: { path: string; ready: (page: Page) => Promise<void>; uses: Library[] }[] = [
  { path: "/", ready: (p) => expect(p.locator("#hero-title")).toBeVisible(), uses: [] },
  { path: "/agents", ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(), uses: [] },
  { path: "/library", ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(), uses: [] },
  { path: "/settings", ready: (p) => expect(p.getByRole("heading", { level: 1 })).toBeVisible(), uses: [] },
  { path: "/auth/login", ready: (p) => expect(p.getByLabel("Email")).toBeVisible(), uses: [] },
  {
    path: "/dashboard",
    ready: (p) => expect(p.locator(".recharts-wrapper").first()).toBeVisible(),
    uses: ["recharts"],
  },
  {
    path: "/knowledge",
    ready: (p) => expect(p.getByLabel(/Knowledge graph with/).first()).toBeVisible(),
    uses: ["d3"],
  },
];

test.describe("heavy libraries", () => {
  for (const { path, ready, uses } of PAGES) {
    test(`${path} loads only ${uses.length ? uses.join(", ") : "the shared code"}`, async ({
      page,
      context,
      baseURL,
    }) => {
      await addSessionCookie(context, baseURL!);
      await blockPrefetch(context);
      const libraries = watchLibraries(page);
      await page.goto(path);
      await ready(page);
      await page.waitForLoadState("networkidle");
      expect([...(await libraries())].sort()).toEqual([...uses].sort());
    });
  }

  test("the Markdown renderer loads when the first answer appears", async ({ page, context }) => {
    await blockPrefetch(context);
    const libraries = watchLibraries(page);
    await page.goto("/");
    await expect(page.locator("#hero-title")).toBeVisible();
    await page.waitForLoadState("networkidle");
    expect(await libraries()).not.toContain("markdown");

    await runResearch(page, "How do large language models work?");
    await waitForAnswer(page, "Large Language Models");
    expect(await libraries()).toContain("markdown");
    // Rendered as Markdown, not left as plain text.
    await expect(
      page.getByRole("region", { name: "Research results" }).locator("h2, h3, strong").first(),
    ).toBeVisible();
  });
});

/**
 * Initial JavaScript of each page, gzipped: the scripts its HTML loads (not
 * the legacy `noModule` polyfills modern browsers skip, and not prefetches).
 * The roadmap's target is 200 KB; React and Next.js alone are about 124 KB, so
 * it isn't met (docs/performance.md). These budgets stop it growing.
 */
const BUDGET_KB: Record<string, number> = {
  "/": 350,
  "/agents": 320,
  "/auth/login": 390,
  "/library": 330,
  "/settings": 320,
  "/settings/schedules": 395,
  "/dashboard": 325,
  "/knowledge": 320,
};

test.describe("production budgets", () => {
  test.skip(!PROD, "needs a production build (E2E_PROD=1)");

  test("initial JavaScript stays within each page's budget", async ({ request }) => {
    const sizes: Record<string, number> = {};
    const cache = new Map<string, number>();
    for (const path of Object.keys(BUDGET_KB)) {
      const html = await (
        await request.get(path, { headers: { cookie: "sb-e2e-auth-token=e2e" } })
      ).text();
      const scripts = [...html.matchAll(/<script([^>]*)src="([^"]+)"([^>]*)>/g)]
        .filter((m) => !/nomodule/i.test(m[1] + m[3]))
        .map((m) => m[2]);
      let total = 0;
      for (const src of new Set(scripts)) {
        if (!cache.has(src)) {
          const body = await (await request.get(src)).body();
          cache.set(src, gzipSync(body, { level: 9 }).length);
        }
        total += cache.get(src)!;
      }
      sizes[path] = Math.round(total / 1024);
    }
    console.log("initial JS (KB gzipped):", JSON.stringify(sizes));
    for (const [path, kb] of Object.entries(sizes)) {
      expect(kb, `${path} initial JS`).toBeLessThanOrEqual(BUDGET_KB[path]);
    }
  });

  test("the dashboard renders its charts in under 2 seconds", async ({ page, context, baseURL }) => {
    await addSessionCookie(context, baseURL!);
    await page.goto("/dashboard");
    await expect(page.locator(".recharts-wrapper")).toHaveCount(2);
    await expect(page.locator(".recharts-wrapper").last()).toBeVisible();
    const ms = await page.evaluate(() => performance.now());
    console.log(`dashboard: charts on screen ${ms.toFixed(0)} ms after navigation started`);
    expect(ms).toBeLessThan(2000);
  });
});
