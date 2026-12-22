import { expect, test, type Locator, type Page } from "@playwright/test";
import { addSessionCookie, waitForAnswer, waitForResearchDone } from "./helpers";

/**
 * Day 29: the main flows with the keyboard alone. Tab order, the arrow keys
 * in radio groups and the graph, focus kept inside dialogs and sheets, and
 * focus returned to the button that opened them.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock data");

/** Presses Tab (or Shift+Tab) until `target` has focus; fails after `max` presses. */
async function tabTo(page: Page, target: Locator, { max = 60, back = false } = {}) {
  await expect(target).toBeVisible();
  for (let i = 0; i < max; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press(back ? "Shift+Tab" : "Tab");
  }
  await expect(target).toBeFocused();
}

/**
 * A focus indicator is drawn: an outline or a ring (a box-shadow with only a
 * spread) on the focused element, or on one of its three nearest ancestors
 * (fields whose wrapper shows focus).
 */
async function expectVisibleFocus(page: Page) {
  const read = () =>
    page.evaluate(() => {
      const out: { tag: string; outline: string; shadow: string }[] = [];
      let el = document.activeElement as HTMLElement | null;
      for (let i = 0; el && i < 4; i++, el = el.parentElement) {
        const s = getComputedStyle(el);
        out.push({ tag: el.tagName.toLowerCase(), outline: `${s.outlineStyle} ${s.outlineWidth}`, shadow: s.boxShadow });
      }
      return out;
    });
  const shown = (styles: Awaited<ReturnType<typeof read>>) =>
    styles.some(
      (s) =>
        (!s.outline.startsWith("none") && !s.outline.endsWith(" 0px")) ||
        /0px 0px 0px (?:[2-9]|1\d)/.test(s.shadow),
    );
  // Rings fade in (a short transition), so wait for them.
  await expect
    .poll(async () => {
      const styles = await read();
      return shown(styles) ? "shown" : `no focus indicator: ${JSON.stringify(styles)}`;
    })
    .toBe("shown");
}

/** Presses Tab `times` times and checks focus never leaves `container`. */
async function expectFocusTrapped(page: Page, container: Locator, times = 12) {
  for (let i = 0; i < times; i++) {
    await page.keyboard.press(i % 3 === 2 ? "Shift+Tab" : "Tab");
    // At either end, focus touches an invisible guard before it wraps around;
    // Firefox shows that moment, so allow it to settle.
    await expect
      .poll(() => container.evaluate((el) => el.contains(document.activeElement)), {
        message: `focus left the dialog after ${i + 1} key presses`,
        timeout: 1_000,
      })
      .toBe(true);
  }
}

test.describe("signed in", () => {
  test.beforeEach(async ({ context, baseURL }) => {
    await addSessionCookie(context, baseURL!);
  });

  test("the skip link is first and jumps past the header", async ({ page }) => {
    await page.goto("/library");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    // The first stop. (`next dev` can put its own overlay first; nothing else may come before it.)
    const skip = page.getByRole("link", { name: "Skip to main content" });
    for (let i = 0; i < 8; i++) {
      await page.keyboard.press("Tab");
      if (await skip.evaluate((el) => el === document.activeElement)) break;
      expect(await page.evaluate(() => document.activeElement?.tagName.toLowerCase())).toBe("nextjs-portal");
    }
    await expect(skip).toBeFocused();
    await expect(skip).toBeInViewport();
    await expectVisibleFocus(page);

    await page.keyboard.press("Enter");
    await expect(page.locator("main#main")).toBeFocused();
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => !!document.activeElement?.closest("main"))).toBe(true);
  });

  test("knowledge graph: filters, the list view and the graph by keyboard", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/knowledge");
    const graph = page.getByRole("group", { name: /Knowledge graph with/ });
    await expect(graph).toBeVisible();

    // A type filter toggles with Space.
    const technology = page.getByRole("checkbox", { name: "Toggle entity type technology" });
    await tabTo(page, technology);
    await expectVisibleFocus(page);
    await expect(technology).toBeChecked();
    await page.keyboard.press("Space");
    await expect(technology).not.toBeChecked();
    await page.keyboard.press("Space");
    await expect(technology).toBeChecked();

    // The list view, and back.
    const list = page.getByRole("button", { name: "List" });
    await tabTo(page, list);
    await page.keyboard.press("Enter");
    await expect(list).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("table")).toBeVisible();
    await page.keyboard.press("Shift+Tab");
    const graphButton = page.getByRole("button", { name: "Graph" });
    await expect(graphButton).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(graphButton).toHaveAttribute("aria-pressed", "true");

    // The graph is one tab stop; the arrow keys move between entities.
    const nodes = page.locator('[data-renderer="svg"] circle[role="button"]');
    await expect(nodes.first()).toBeVisible();
    const tabStop = page.locator('[data-renderer="svg"] circle[tabindex="0"]');
    await expect(tabStop).toHaveCount(1);
    await tabTo(page, tabStop);
    await expectVisibleFocus(page);
    const first = await page.evaluate(() => document.activeElement?.getAttribute("aria-label"));
    expect(first).toMatch(/^Entity /);
    await page.keyboard.press("ArrowRight");
    const second = await page.evaluate(() => document.activeElement?.getAttribute("aria-label"));
    expect(second).toMatch(/^Entity /);
    expect(second).not.toBe(first);
    await page.keyboard.press("ArrowLeft");
    expect(await page.evaluate(() => document.activeElement?.getAttribute("aria-label"))).toBe(first);

    // Enter opens the entity; Escape closes it and focus comes back to the node.
    await page.keyboard.press("Enter");
    const detail = page.getByRole("dialog");
    await expect(detail).toBeVisible();
    await expectFocusTrapped(page, detail);
    await page.keyboard.press("Escape");
    await expect(detail).toBeHidden();
    expect(await page.evaluate(() => document.activeElement?.getAttribute("aria-label"))).toBe(first);

    // Tab leaves the graph instead of walking through every entity.
    await page.keyboard.press("Tab");
    expect(await page.evaluate(() => document.activeElement?.tagName.toLowerCase())).not.toBe("circle");
  });

  test("dashboard: suggestions by keyboard, and focus stays near a dismissed card", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto("/dashboard");
    const section = page.getByRole("region", { name: "Suggested research" });
    const cards = section.getByRole("listitem");
    await expect(cards).toHaveCount(4);

    const checkNow = page.getByRole("button", { name: "Check now" });
    await tabTo(page, checkNow);
    await expectVisibleFocus(page);
    await page.keyboard.press("Tab");
    await expect(cards.nth(0).getByRole("link", { name: "Research now" })).toBeFocused();
    await expectVisibleFocus(page);
    await page.keyboard.press("Tab");
    const dismiss = cards.nth(0).getByRole("button", { name: /^Dismiss: / });
    await expect(dismiss).toBeFocused();

    await page.keyboard.press("Enter");
    await expect(cards).toHaveCount(3);
    // Focus moves into the card that took its place, not back to the page.
    expect(await cards.nth(0).evaluate((el) => el.contains(document.activeElement))).toBe(true);

    // The charts are reachable and have real names.
    await tabTo(page, page.getByRole("application", { name: "Researches per week" }));
    await tabTo(page, page.getByRole("button", { name: "Success" }));
    await page.keyboard.press("Enter");
    await expect(page.getByRole("columnheader", { name: "Success" })).toHaveAttribute("aria-sort", /ascending|descending/);
  });

  test("session page: share dialog and sheets keep focus inside and return it", async ({ page }) => {
    // Under 1280 px the sources open in a sheet.
    await page.setViewportSize({ width: 1024, height: 800 });
    await page.goto("/session/s-001");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

    const share = page.getByRole("button", { name: "Share session" });
    await tabTo(page, share);
    await page.keyboard.press("Enter");
    const dialog = page.getByRole("dialog");
    await expect(dialog).toBeVisible();
    expect(await dialog.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    await expectFocusTrapped(page, dialog);
    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(share).toBeFocused();

    const trace = page.getByRole("button", { name: "View agent trace" });
    await tabTo(page, trace);
    await page.keyboard.press("Enter");
    const sheet = page.getByRole("dialog", { name: "Agent trace" });
    await expect(sheet).toBeVisible();
    await expectFocusTrapped(page, sheet);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(trace).toBeFocused();

    const sources = page.getByRole("button", { name: "Sources (3)" });
    await tabTo(page, sources);
    await page.keyboard.press("Enter");
    const sourceSheet = page.getByRole("dialog", { name: /Sources/ });
    await expect(sourceSheet).toBeVisible();
    await expectFocusTrapped(page, sourceSheet);
    await page.keyboard.press("Escape");
    await expect(sourceSheet).toBeHidden();
    await expect(sources).toBeFocused();

    // The follow-up question is reachable after the answers.
    await tabTo(page, page.getByPlaceholder(/Ask a follow-up question/));
    await expectVisibleFocus(page);
  });
});

test("home: a research from the keyboard alone", async ({ page }) => {
  await page.goto("/");
  const query = page.getByLabel("Research query");
  await tabTo(page, query);
  await page.keyboard.type("How do Raft and Paxos differ?");

  // Depth is one tab stop; the arrow keys pick the depth.
  await page.keyboard.press("Tab");
  const standard = page.getByRole("radio", { name: "Standard" });
  await expect(standard).toBeFocused();
  await expectVisibleFocus(page);
  await page.keyboard.press("ArrowLeft");
  const quick = page.getByRole("radio", { name: "Quick" });
  await expect(quick).toBeFocused();
  await expect(quick).toHaveAttribute("aria-checked", "true");

  // Next: the Research button, then the sources, which toggle with Space.
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Research", exact: true })).toBeFocused();
  await page.keyboard.press("Tab");
  const source = page.getByRole("group", { name: "Sources" }).getByRole("switch").first();
  await expect(source).toBeFocused();
  await expect(source).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Space");
  await expect(source).toHaveAttribute("aria-checked", "false");
  await page.keyboard.press("Space");
  await expect(source).toHaveAttribute("aria-checked", "true");

  // Back to the question; Enter runs the research.
  await tabTo(page, query, { back: true });
  await page.keyboard.press("Enter");
  await waitForAnswer(page, "Large Language Models");
  await waitForResearchDone(page, 30_000);
});

test("sign in: fields in order, and Enter submits", async ({ page }) => {
  await page.goto("/auth/login");
  const email = page.getByLabel("Email");
  await tabTo(page, email);
  await expectVisibleFocus(page);
  await page.keyboard.type("person@example.com");
  await page.keyboard.press("Tab");
  const password = page.getByLabel("Password");
  await expect(password).toBeFocused();
  await page.keyboard.type("not-a-real-password");
  await page.keyboard.press("Enter");
  // Without Supabase keys the form reports that sign-in failed, in an alert.
  await expect(page.getByRole("alert").filter({ hasText: /\S/ })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeFocused();
});
