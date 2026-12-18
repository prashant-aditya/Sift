import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie } from "./helpers";

/**
 * Knowledge graph (Phase 3 exit): render speed, entity detail, filters.
 * Mock mode only: the graph is generated (`?mock_nodes=` sets its size).
 * Against a real server (E2E_BASE_URL) see knowledge-live.spec.ts.
 */
test.skip(!!process.env.E2E_BASE_URL, "mock-mode spec");

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
});

const graph = (page: Page) => page.getByTestId("knowledge-graph");
const counts = (page: Page) => page.getByTestId("graph-counts");

async function nodeCount(page: Page): Promise<number> {
  const text = (await counts(page).textContent()) ?? "";
  return Number(text.match(/(\d+) nodes/)?.[1] ?? NaN);
}

async function waitForGraph(page: Page) {
  await expect(graph(page)).toHaveAttribute("data-graph-ready", "true", { timeout: 30_000 });
}

test("renders a 200-entity graph in under 1 second", async ({ page }) => {
  await page.goto("/knowledge?mock_nodes=200");
  await waitForGraph(page);

  await expect(counts(page)).toHaveText(/^200 nodes/);
  await expect(graph(page)).toHaveAttribute("data-renderer", "canvas");
  await expect(page.getByRole("img", { name: /Knowledge graph with 200 entities/ })).toBeVisible();

  const renderMs = await page.evaluate(() => {
    const data = performance.getEntriesByName("sift:graph-data").at(-1);
    const drawn = performance.getEntriesByName("sift:graph-drawn").at(-1);
    return data && drawn ? drawn.startTime - data.startTime : Number.NaN;
  });
  console.log(`200-node graph: first frame ${renderMs.toFixed(0)} ms after data`);
  expect(renderMs).toBeGreaterThanOrEqual(0);
  expect(renderMs).toBeLessThan(1000);
});

test("nodes are labelled, keyboard and mouse open entity detail", async ({ page }) => {
  await page.goto("/knowledge");
  await waitForGraph(page);
  await expect(graph(page)).toHaveAttribute("data-renderer", "svg");

  const nodes = page.getByRole("button", { name: /^Entity .+, .+$/ });
  await expect(nodes).toHaveCount(await nodeCount(page));
  const label = (await nodes.first().getAttribute("aria-label"))!;
  const [, name, type] = label.match(/^Entity (.+), (.+)$/)!;

  // Keyboard: focus a node and press Enter.
  await nodes.first().focus();
  await page.keyboard.press("Enter");
  const detail = page.getByRole("dialog");
  await expect(detail.getByRole("heading", { name })).toBeVisible();
  await expect(detail.getByText(type, { exact: true }).first()).toBeVisible();
  const timeline = detail.getByRole("list", { name: "Sessions that mention this entity" });
  await expect(timeline.getByRole("link").first()).toHaveAttribute("href", /^\/session\/s-\d+$/);
  await expect(detail.getByRole("button", { name: "Research more" })).toBeEnabled();

  // Related entity: selecting one switches to its neighbourhood.
  const related = detail
    .getByRole("button")
    .filter({ hasText: /mentions$/ })
    .first();
  const hasRelated = (await related.count()) > 0;
  if (hasRelated) {
    const relatedName = (await related.locator("span").first().textContent())!;
    await related.click();
    await expect(detail.getByRole("heading", { name: relatedName })).toBeVisible();
  }
  await page.keyboard.press("Escape");
  await expect(detail).toBeHidden();
  if (hasRelated) {
    // The sheet made the page inert; check the view once it is closed.
    await expect(page.getByRole("button", { name: "Neighborhood" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await page.getByRole("button", { name: "Full" }).click();
  }

  // Mouse: click another node once the layout has settled.
  await nodes.nth(1).click();
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("type, min-mentions and session filters update the graph", async ({ page }) => {
  await page.goto("/knowledge");
  await waitForGraph(page);
  const total = await nodeCount(page);
  const filters = page.locator("div").filter({ has: page.getByText("Filters", { exact: true }) }).first();

  // Entity type: unchecking a type removes exactly its nodes.
  const typeBox = page.getByRole("checkbox", { name: /^Toggle entity type / }).first();
  const typeRow = typeBox.locator("xpath=..");
  const typeCount = Number((await typeRow.locator("span").last().textContent())!.trim());
  await typeBox.click();
  await expect(counts(page)).toHaveText(new RegExp(`^${total - typeCount} nodes`));
  await typeBox.click();
  await expect(counts(page)).toHaveText(new RegExp(`^${total} nodes`));

  // Min mentions: the slider's maximum keeps only the most-mentioned entities.
  const slider = page.getByRole("slider", { name: "Minimum mention count" });
  await slider.focus();
  await page.keyboard.press("End");
  await expect.poll(() => nodeCount(page)).toBeLessThan(total);
  await expect.poll(() => nodeCount(page)).toBeGreaterThan(0);
  await page.keyboard.press("Home");
  await expect(counts(page)).toHaveText(new RegExp(`^${total} nodes`));

  // Session: picking one shows that session's graph; "Full" goes back.
  const sessionSelect = page.getByRole("combobox", { name: "Filter graph by session" });
  await expect(sessionSelect).toHaveText(/All sessions/);
  await sessionSelect.click();
  await page.getByRole("option", { name: "Transformer architecture deep dive" }).click();
  await expect(page.getByRole("button", { name: "Session" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  await expect(sessionSelect).toHaveText(/Transformer architecture deep dive/);
  await waitForGraph(page);
  await expect.poll(() => nodeCount(page)).toBeLessThan(total);

  await page.getByRole("button", { name: "Full" }).click();
  await expect(counts(page)).toHaveText(new RegExp(`^${total} nodes`));
  await expect(sessionSelect).toHaveText(/All sessions/);
  await expect(filters).toBeVisible();
});

test("hiding every type shows an empty state that resets the filters", async ({ page }) => {
  await page.goto("/knowledge");
  await waitForGraph(page);
  const total = await nodeCount(page);

  const boxes = page.getByRole("checkbox", { name: /^Toggle entity type / });
  for (let i = 0, n = await boxes.count(); i < n; i++) await boxes.nth(i).click();

  await expect(page.getByText("No entities match these filters")).toBeVisible();
  await page.getByRole("button", { name: "Reset filters" }).click();
  await expect(counts(page)).toHaveText(new RegExp(`^${total} nodes`));
});

test("hover highlights neighbours, wheel zooms and nodes can be dragged", async ({ page }) => {
  await page.goto("/knowledge");
  await waitForGraph(page);
  const svg = graph(page).locator("svg");
  const nodes = page.getByRole("button", { name: /^Entity .+, .+$/ });
  // Let the force layout settle so positions are stable.
  await page.waitForTimeout(2500);

  // Hover: unrelated nodes fade.
  await nodes.first().hover();
  await expect(svg.locator('circle[opacity="0.15"]').first()).toBeAttached();
  await page.mouse.move(5, 5);
  await expect(svg.locator('circle[opacity="0.15"]')).toHaveCount(0);

  // Zoom: the wheel scales the graph layer.
  const box = (await svg.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, -400);
  await expect(svg.locator("g").first()).toHaveAttribute("transform", /scale\((?!1\))/);

  // Drag: the node follows the pointer while held.
  const target = nodes.nth(2);
  const before = (await target.boundingBox())!;
  const start = { x: before.x + before.width / 2, y: before.y + before.height / 2 };
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 60, start.y + 40, { steps: 8 });
  const during = (await target.boundingBox())!;
  await page.mouse.up();
  expect(Math.abs(during.x - before.x - 60)).toBeLessThan(20);
  expect(Math.abs(during.y - before.y - 40)).toBeLessThan(20);
});
