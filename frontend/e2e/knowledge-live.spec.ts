import { expect, test, type Page } from "@playwright/test";
import { addSessionCookie, signApiRequests, watchApiProblems } from "./helpers";

/**
 * The knowledge graph against a real backend (no mock data):
 *   E2E_BASE_URL=http://localhost:3000 E2E_API_TOKEN=<jwt> npx playwright test knowledge-live
 * Needs a signed-in user whose research produced a "kafka" entity
 * (e.g. "Kafka vs RabbitMQ for event streaming") and at least two sessions with entities.
 */
test.skip(
  !process.env.E2E_BASE_URL || !process.env.E2E_API_TOKEN,
  "needs a real backend and E2E_API_TOKEN",
);

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

const graph = (page: Page) => page.getByTestId("knowledge-graph");
const counts = (page: Page) => page.getByTestId("graph-counts");
const nodeCount = async (page: Page) =>
  Number(((await counts(page).textContent()) ?? "").match(/(\d+) nodes/)?.[1] ?? NaN);

test("graph, entity detail and session filter use the backend", async ({ page }) => {
  const problems = watchApiProblems(page);
  const graphResponse = page.waitForResponse((r) => r.url().endsWith("/api/v1/knowledge/graph"));

  await page.goto("/knowledge");
  const body = await (await graphResponse).json();
  await expect(graph(page)).toHaveAttribute("data-graph-ready", "true", { timeout: 30_000 });
  await expect(page.getByText(/Demo data/)).toHaveCount(0);
  const total = await nodeCount(page);
  expect(total).toBe(body.nodes.length);
  expect(total).toBeGreaterThan(0);

  // The session filter loads /sessions/{id}/graph. Scoping to one session also
  // keeps the graph under the 100-node canvas threshold, so nodes are buttons.
  const select = page.getByRole("combobox", { name: "Filter graph by session" });
  const pickSession = async (name: RegExp) => {
    await select.click();
    const sessionGraph = page.waitForResponse((r) => /\/api\/v1\/sessions\/[^/]+\/graph$/.test(r.url()));
    await page.getByRole("option", { name }).first().click();
    const scoped = await (await sessionGraph).json();
    await expect(counts(page)).toHaveText(new RegExp(`^${scoped.nodes.length} nodes`));
    expect(scoped.nodes.length).toBeLessThan(total);
    await expect(select).toHaveText(name);
  };
  await pickSession(/Kafka vs RabbitMQ/);

  // Entity detail comes from /knowledge/entities/{name}: aliases and timeline.
  const kafka = page.getByRole("button", { name: "Entity kafka, technology" });
  await kafka.focus();
  await page.keyboard.press("Enter");
  const detail = page.getByRole("dialog");
  await expect(detail.getByRole("heading", { name: "kafka" })).toBeVisible();
  await expect(detail.getByText("apache kafka")).toBeVisible();
  const timeline = detail.getByRole("list", { name: "Sessions that mention this entity" });
  await expect(timeline.getByRole("link").first()).toHaveAttribute(
    "href",
    /^\/session\/[0-9a-f-]{36}$/,
  );
  await expect(timeline).toContainText("Kafka vs RabbitMQ for event streaming");
  await page.keyboard.press("Escape");

  await pickSession(/PostgreSQL MVCC/);

  // Background entity extraction can grow the graph mid-test, so compare
  // with what the page itself received, not the count from page load.
  const fullAgain = page.waitForResponse((r) => r.url().endsWith("/api/v1/knowledge/graph"));
  await page.getByRole("button", { name: "Full" }).click();
  const refreshed = await (await fullAgain).json();
  expect(refreshed.nodes.length).toBeGreaterThanOrEqual(total);
  await expect(counts(page)).toHaveText(new RegExp(`^${refreshed.nodes.length} nodes`));

  expect(problems).toEqual([]);
});
