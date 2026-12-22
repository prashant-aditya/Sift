import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, runResearch, waitForAnswer, waitForResearchDone } from "./helpers";

/**
 * Day 29: with "reduce motion" set in the operating system, nothing on the
 * page animates. CSS animations and transitions finish at once (globals.css),
 * the knowledge graph appears already laid out, charts draw without
 * animating, and pages don't fade in.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock data");

/** CSS animations, transitions and Web Animations still running and longer than 1 ms. */
function runningAnimations(page: Page) {
  return page.evaluate(() =>
    document
      .getAnimations()
      .filter((a) => a.playState === "running")
      .map((a) => {
        const timing = a.effect?.getComputedTiming();
        const target = (a.effect as KeyframeEffect | null)?.target as Element | null;
        return {
          name:
            (a as CSSAnimation).animationName ??
            (a as CSSTransition).transitionProperty ??
            a.constructor.name,
          duration: Number(timing?.duration ?? 0),
          iterations: timing?.iterations,
          target: target?.outerHTML.slice(0, 90) ?? "",
        };
      })
      .filter((a) => a.duration > 1 || a.iterations === Infinity),
  );
}

async function startResearch(page: Page) {
  await page.goto("/");
  await runResearch(page, "How do Raft and Paxos differ?");
  // Mid-run: "New research" is disabled until the run ends.
  await expect(page.getByRole("button", { name: "New research" })).toBeDisabled();
}

test.describe("with reduced motion", () => {
  test.use({ contextOptions: { reducedMotion: "reduce" } });

  test("a research runs without animation", async ({ page }) => {
    await startResearch(page);
    expect(await runningAnimations(page)).toEqual([]);
    await waitForAnswer(page, "Large Language Models");
    expect(await runningAnimations(page)).toEqual([]);
    await waitForResearchDone(page, 30_000);
    expect(await runningAnimations(page)).toEqual([]);
  });

  test.describe("signed in", () => {
    test.beforeEach(async ({ context, baseURL }) => {
      await addSessionCookie(context, baseURL!);
    });

    test("the knowledge graph appears already laid out", async ({ page }) => {
      await page.goto("/knowledge");
      const nodes = page.locator('[data-renderer="svg"] circle');
      await expect(nodes.first()).toBeVisible();
      const positions = () =>
        nodes.evaluateAll((els) => els.slice(0, 10).map((el) => `${el.getAttribute("cx")},${el.getAttribute("cy")}`));
      const first = await positions();
      await page.waitForTimeout(400);
      expect(await positions()).toEqual(first);
      expect(await runningAnimations(page)).toEqual([]);
    });

    test("dashboard charts draw without animating", async ({ page }) => {
      await page.goto("/dashboard");
      const area = page.locator("path.recharts-area-area").first();
      await expect(area).toBeVisible();
      const shape = await area.getAttribute("d");
      await page.waitForTimeout(400);
      expect(await area.getAttribute("d")).toBe(shape);
      expect(await runningAnimations(page)).toEqual([]);
    });

    test("moving between pages doesn't fade", async ({ page }) => {
      await page.goto("/session/s-001");
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      await page.getByRole("main").getByRole("link", { name: "Library" }).click();
      await expect(page).toHaveURL(/\/library/);
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
      const main = page.locator("main#main");
      expect(await main.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
      expect(await main.evaluate((el) => el.getAnimations().length)).toBe(0);
    });
  });
});

// Controls: without reduced motion the same checks find motion, so they can fail.
test.describe("without reduced motion", () => {
  test("a research animates", async ({ page }) => {
    await startResearch(page);
    expect((await runningAnimations(page)).length).toBeGreaterThan(0);
  });

  test("a page change fades in, but the first page load doesn't", async ({ page, context, baseURL }) => {
    await addSessionCookie(context, baseURL!);
    await page.goto("/session/s-001");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const main = page.locator("main#main");
    expect(await main.evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
    await page.getByRole("main").getByRole("link", { name: "Library" }).click();
    await expect(page).toHaveURL(/\/library/);
    expect(await main.evaluate((el) => getComputedStyle(el).animationName)).not.toBe("none");
  });
});
