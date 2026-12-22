import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, runResearch } from "./helpers";

/**
 * The moving background, pointer cursors, hover light and scroll effects.
 * With reduced motion the same page must hold still and still be complete.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock data");

const SKY = "[data-cosmic] canvas";

async function skyReady(page: Page) {
  await expect(page.locator(`${SKY}[data-ready=true]`)).toBeAttached();
}

/** The sky's pixels as text, to compare two moments. */
function snapshot(page: Page) {
  return page.locator(SKY).evaluate((el) => (el as HTMLCanvasElement).toDataURL());
}

/** How strongly the sky is drawn (sum of alpha) in a box around a point. */
function ink(page: Page, x: number, y: number, r = 90) {
  return page.locator(SKY).evaluate(
    (el, [cx, cy, radius]) => {
      const canvas = el as HTMLCanvasElement;
      const k = canvas.width / canvas.getBoundingClientRect().width;
      const { data } = canvas
        .getContext("2d")!
        .getImageData((cx - radius) * k, (cy - radius) * k, radius * 2 * k, radius * 2 * k);
      let sum = 0;
      for (let i = 3; i < data.length; i += 4) sum += data[i];
      return sum;
    },
    [x, y, r],
  );
}

test("the sky moves, reacts to the pointer and never blocks a click", async ({ page }) => {
  await page.goto("/");
  await skyReady(page);
  const sky = page.locator("[data-cosmic]");
  await expect(sky).toHaveAttribute("aria-hidden", "true");
  expect(await sky.evaluate((el) => getComputedStyle(el).pointerEvents)).toBe("none");

  const first = await snapshot(page);
  await page.waitForTimeout(400);
  expect(await snapshot(page)).not.toBe(first);

  const before = await ink(page, 300, 300);
  await page.mouse.move(290, 290);
  await page.mouse.move(300, 300);
  await expect.poll(() => ink(page, 300, 300)).toBeGreaterThan(before * 2);

  await page.getByRole("radio", { name: "Deep" }).click();
  await expect(page.getByRole("radio", { name: "Deep" })).toHaveAttribute("aria-checked", "true");
});

test("the sky rests while the tab is hidden", async ({ page }) => {
  await page.goto("/");
  await skyReady(page);
  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  const first = await snapshot(page);
  await page.waitForTimeout(400);
  expect(await snapshot(page)).toBe(first);
});

test("the sky is calmer where people read and work", async ({ page, context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await page.goto("/");
  await expect(page.locator("[data-cosmic]")).toHaveAttribute("data-cosmic", "full");
  await runResearch(page, "How do Raft and Paxos differ?");
  await expect(page.locator("[data-cosmic]")).toHaveAttribute("data-cosmic", "quiet");
  await page.goto("/library");
  await expect(page.locator("[data-cosmic]")).toHaveAttribute("data-cosmic", "quiet");
});

test("everything that can be clicked shows the hand cursor", async ({ page, context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  for (const path of ["/", "/agents", "/library", "/dashboard", "/knowledge", "/settings", "/settings/schedules", "/auth/login"]) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const { checked, wrong } = await page.evaluate(() => {
      const controls = [
        ...document.querySelectorAll<HTMLElement>(
          "a[href], button, select, [role=button], [role=radio], [role=switch], [role=checkbox], [role=tab]",
        ),
      ].filter((el) => el.checkVisibility() && !el.closest("nextjs-portal, [inert], svg"));
      const off = (el: HTMLElement) => el.matches(":disabled, [aria-disabled=true], [data-disabled]");
      return {
        checked: controls.length,
        wrong: controls
          .filter((el) => getComputedStyle(el).cursor !== (off(el) ? "not-allowed" : "pointer"))
          .map((el) => `${el.tagName} "${(el.getAttribute("aria-label") ?? el.textContent ?? "").trim().slice(0, 40)}": ${getComputedStyle(el).cursor}`),
      };
    });
    expect(checked, `controls on ${path}`).toBeGreaterThan(2);
    expect(wrong, `cursors on ${path}`).toEqual([]);
  }
});

test("a card lights up under the pointer", async ({ page }) => {
  await page.goto("/agents");
  await skyReady(page);
  const card = page.getByRole("list", { name: "Agents" }).getByRole("listitem").first();
  const light = () => card.evaluate((el) => Number(getComputedStyle(el, "::before").opacity));
  expect(await light()).toBe(0);
  await card.hover({ position: { x: 40, y: 30 } });
  await expect.poll(light).toBe(1);
  expect(await card.evaluate((el) => el.style.getPropertyValue("--mx"))).toMatch(/^(39|40|41)px$/);
});

test("landing sections come into place as the page is scrolled", async ({ page }) => {
  await page.goto("/");
  await skyReady(page);
  const steps = page.locator("#how-it-works li");
  const opacity = () => steps.first().evaluate((el) => Number(getComputedStyle(el).opacity));
  expect(await opacity()).toBeLessThan(0.2);
  await page.locator("#how-title").evaluate((el) => el.scrollIntoView({ block: "start", behavior: "instant" }));
  await expect.poll(opacity).toBe(1);

  // At the end of the page everything has arrived and the progress line is full.
  await page.locator("main").evaluate((el) => el.scrollTo({ top: el.scrollHeight, behavior: "instant" }));
  await expect
    .poll(() => page.locator(".scroll-progress").evaluate((el) => new DOMMatrix(getComputedStyle(el).transform).a))
    .toBeGreaterThan(0.99);
  const faded = await page
    .locator(".reveal")
    .evaluateAll((els) => els.filter((el) => Number(getComputedStyle(el).opacity) < 1).length);
  expect(faded).toBe(0);
});

test("the AI Agents page fills in a Deep research", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("navigation", { name: "Product" }).getByRole("link", { name: "AI agents" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "AI Agents" })).toBeVisible();
  await page.getByRole("radio", { name: "Theory" }).click();
  await page.getByRole("link", { name: "Try this question" }).click();
  await expect(page.getByRole("radio", { name: "Deep" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByLabel("Research query")).toHaveValue("Why does Raft need a leader?");
  // Filled in, not started.
  await expect(page.getByRole("region", { name: "Research results" })).toHaveCount(0);
});

test.describe("with reduced motion", () => {
  test.use({ contextOptions: { reducedMotion: "reduce" } });

  test("the sky is drawn once and holds still", async ({ page }) => {
    await page.goto("/");
    await skyReady(page);
    expect(await ink(page, 640, 360, 300)).toBeGreaterThan(0);
    const first = await snapshot(page);
    await page.mouse.move(200, 200);
    await page.mouse.move(420, 360);
    await page.mouse.down();
    await page.mouse.up();
    await page.waitForTimeout(400);
    expect(await snapshot(page)).toBe(first);
  });

  test("the landing is complete without scrolling", async ({ page }) => {
    await page.goto("/");
    await expect(page.locator("#hero-title")).toBeVisible();
    const faded = await page
      .locator(".reveal")
      .evaluateAll((els) => els.filter((el) => Number(getComputedStyle(el).opacity) < 1).length);
    expect(faded).toBe(0);
    await expect(page.locator(".scroll-progress")).toBeHidden();
  });
});
