import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie } from "./helpers";

/**
 * Layout check (M4.5): at phone, tablet, laptop and desktop widths, no page
 * scrolls sideways, no two controls overlap, and no text is clipped by its
 * box. Runs in mock mode, so every page has content.
 */

const WIDTHS = [390, 768, 1280, 1440];
const PAGES = [
  "/",
  "/agents",
  "/library",
  "/knowledge",
  "/dashboard",
  "/settings",
  "/settings/schedules",
  "/session/s-001",
  "/auth/login",
  "/auth/signup",
];

type Problem = string;

/** Runs in the page: returns a list of layout problems. */
async function findLayoutProblems(page: Page): Promise<Problem[]> {
  return page.evaluate(() => {
    const problems: string[] = [];
    const describe = (el: Element) => {
      const name =
        el.getAttribute("aria-label") ||
        (el.textContent ?? "").trim().replace(/\s+/g, " ").slice(0, 40) ||
        el.tagName.toLowerCase();
      return `${el.tagName.toLowerCase()} "${name}"`;
    };
    // An open dialog covers the page (it has a backdrop): only it is checked.
    const dialog = document.querySelector("[role=dialog]");
    const ignored = (el: Element) =>
      Boolean(dialog && !dialog.contains(el)) ||
      Boolean(
        el.closest(
          "svg, canvas, [inert], [aria-hidden='true'], nextjs-portal, [data-sonner-toaster], [data-layout-ignore]",
        ),
      );
    const visible = (el: Element) => {
      const style = getComputedStyle(el);
      if (style.visibility === "hidden" || style.display === "none" || Number(style.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      // Visually hidden helpers (sr-only) are 1 px boxes.
      return r.width > 2 && r.height > 2;
    };

    // 1. Nothing scrolls sideways: the page, or the app's scrolling main area.
    for (const box of [document.scrollingElement, document.querySelector("main")]) {
      if (box && box.scrollWidth > box.clientWidth + 1) {
        problems.push(`horizontal overflow in ${box.tagName.toLowerCase()}: ${box.scrollWidth} > ${box.clientWidth}`);
      }
    }

    // 1b. Boxes inside the page don't scroll sideways either, unless they are
    // meant to (marked data-scroll-x, e.g. a wide table on a phone).
    for (const box of document.querySelectorAll("main *")) {
      if (ignored(box) || box.closest("[data-scroll-x]") || !visible(box)) continue;
      const style = getComputedStyle(box);
      if (!["auto", "scroll"].includes(style.overflowX)) continue;
      if (box.scrollWidth > box.clientWidth + 1) {
        problems.push(`sideways scroll inside ${describe(box)}: ${box.scrollWidth} > ${box.clientWidth}`);
      }
    }

    // 2. No two controls overlap (one inside the other is fine). A sticky bar
    // floats over the content scrolling under it by design (it has an opaque
    // backdrop); fixed-position layers are still checked.
    const stickyRoot = (el: Element): Element | null => {
      for (let n: Element | null = el; n; n = n.parentElement) {
        if (getComputedStyle(n).position === "sticky") return n;
      }
      return null;
    };
    // Only the part a person can see counts: a list item scrolled out of its
    // scroll box is clipped there, it doesn't sit on top of what follows.
    const visibleRect = (el: Element): DOMRect | null => {
      let r = el.getBoundingClientRect();
      for (let n = el.parentElement; n; n = n.parentElement) {
        const s = getComputedStyle(n);
        if (s.overflowX === "visible" && s.overflowY === "visible") continue;
        const c = n.getBoundingClientRect();
        const left = s.overflowX === "visible" ? r.left : Math.max(r.left, c.left);
        const right = s.overflowX === "visible" ? r.right : Math.min(r.right, c.right);
        const top = s.overflowY === "visible" ? r.top : Math.max(r.top, c.top);
        const bottom = s.overflowY === "visible" ? r.bottom : Math.min(r.bottom, c.bottom);
        if (right - left <= 0 || bottom - top <= 0) return null;
        r = new DOMRect(left, top, right - left, bottom - top);
      }
      return r;
    };
    const candidates = [
      ...document.querySelectorAll(
        "a[href], button, input:not([type=hidden]), select, textarea, [role=button], [role=switch], [role=checkbox], [role=radio], [role=tab], [role=combobox]",
      ),
    ].filter((el) => !ignored(el) && visible(el));
    const controls: Element[] = [];
    const rects: DOMRect[] = [];
    for (const el of candidates) {
      const r = visibleRect(el);
      if (r) {
        controls.push(el);
        rects.push(r);
      }
    }
    for (let i = 0; i < controls.length; i++) {
      for (let j = i + 1; j < controls.length; j++) {
        const a = controls[i];
        const b = controls[j];
        if (a.contains(b) || b.contains(a)) continue;
        // A label wrapping its own input, or a control and its label.
        if (a.closest("label") && a.closest("label") === b.closest("label")) continue;
        if (stickyRoot(a) !== stickyRoot(b)) continue;
        const ra = rects[i];
        const rb = rects[j];
        const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left);
        const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top);
        if (w > 2 && h > 2) problems.push(`overlap: ${describe(a)} and ${describe(b)} (${Math.round(w)}×${Math.round(h)} px)`);
      }
    }

    // 3. No text clipped by an overflow-hidden box (ellipsis and line clamps are deliberate).
    const texty = [
      ...document.querySelectorAll("h1, h2, h3, h4, p, label, button, a, span, td, th, li, dt, dd"),
    ].filter((el) => {
      if (ignored(el) || !visible(el)) return false;
      return [...el.childNodes].some((n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? "").trim());
    });
    for (const el of texty) {
      const style = getComputedStyle(el);
      const hiddenX = ["hidden", "clip"].includes(style.overflowX);
      const hiddenY = ["hidden", "clip"].includes(style.overflowY);
      const clampsLines = style.webkitLineClamp !== "none" && style.webkitLineClamp !== "";
      if (hiddenX && style.textOverflow !== "ellipsis" && el.scrollWidth > el.clientWidth + 1) {
        problems.push(`text clipped sideways: ${describe(el)} (${el.scrollWidth} > ${el.clientWidth})`);
      }
      if (hiddenY && !clampsLines && el.scrollHeight > el.clientHeight + 2) {
        problems.push(`text clipped vertically: ${describe(el)} (${el.scrollHeight} > ${el.clientHeight})`);
      }
    }
    return [...new Set(problems)];
  });
}

test.describe("layout: no overlaps, clipping or sideways scroll", () => {
  test.beforeEach(async ({ context, baseURL }) => {
    await addSessionCookie(context, baseURL!);
  });

  for (const width of WIDTHS) {
    for (const path of PAGES) {
      test(`${path} at ${width}px`, async ({ page }) => {
        await page.emulateMedia({ reducedMotion: "reduce" });
        await page.setViewportSize({ width, height: 900 });
        await page.goto(path, { waitUntil: "load" });
        await page.waitForLoadState("networkidle");
        // Let fonts and client data settle.
        await page.evaluate(() => document.fonts.ready);
        await page.waitForTimeout(400);
        expect(await findLayoutProblems(page)).toEqual([]);
      });
    }
  }
});

test.describe("layout: Deep research with the agent's reasoning open", () => {
  test.skip(!!process.env.E2E_BASE_URL, "uses the mock agent stream");

  for (const width of WIDTHS) {
    test(`research workspace at ${width}px`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/", { waitUntil: "load" });
      await page.getByRole("radio", { name: "Deep" }).click();
      await page.getByLabel("Research query").fill("How do large language models work?");
      await page.getByRole("button", { name: "Research", exact: true }).click();
      const panel = page.getByRole("region", { name: "Agent reasoning" });
      await panel.getByRole("switch", { name: "Show agent reasoning" }).click();
      await expect(panel.getByRole("log").getByRole("listitem")).toHaveCount(3, { timeout: 15_000 });
      await panel.getByRole("button", { name: "Show details for step 3" }).click();
      await expect(page.getByRole("button", { name: "New research" })).toBeEnabled({ timeout: 30_000 });
      await page.waitForTimeout(400);
      expect(await findLayoutProblems(page)).toEqual([]);
    });
  }
});

test.describe("layout: the agent trace open", () => {
  test.skip(!!process.env.E2E_BASE_URL, "uses the mock agent stream");

  for (const width of WIDTHS) {
    test(`agent trace at ${width}px`, async ({ page }) => {
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.setViewportSize({ width, height: 900 });
      await page.goto("/", { waitUntil: "load" });
      await page.getByRole("radio", { name: "Deep" }).click();
      await page.getByLabel("Research query").fill("Transformers vs RNNs for machine translation");
      await page.getByRole("button", { name: "Research", exact: true }).click();
      await expect(page.getByRole("button", { name: "New research" })).toBeEnabled({ timeout: 30_000 });
      await page.getByRole("button", { name: "View agent trace" }).click();
      const sheet = page.getByRole("dialog", { name: "Agent trace" });
      await sheet.getByRole("button", { name: "Show details for Fact-checker step 2" }).click();
      await page.waitForTimeout(400);
      expect(await findLayoutProblems(page)).toEqual([]);
    });
  }
});
