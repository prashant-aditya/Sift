import { test, expect, type Page } from "@playwright/test";
import { runResearch, waitForAnswer } from "./helpers";

/**
 * Day 25: the agent's reasoning panel during Deep research (mock stream).
 * Live runs are in agent-live.spec.ts.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock agent stream");

async function startDeepResearch(page: Page) {
  await page.goto("/");
  await page.getByRole("radiogroup", { name: "Research depth" }).getByRole("radio", { name: "Deep" }).click();
  await runResearch(page, "How do large language models work?");
  return page.getByRole("region", { name: "Agent reasoning" });
}

test("the agent's steps stream in behind a switch that is off by default", async ({ page }) => {
  const panel = await startDeepResearch(page);

  // Shown as soon as the agent reports, collapsed, with a live status line.
  await expect(panel).toBeVisible();
  const toggle = panel.getByRole("switch", { name: "Show agent reasoning" });
  await expect(toggle).not.toBeChecked();
  await expect(panel.getByRole("log")).toHaveCount(0);
  await expect(panel.getByTestId("agent-headline")).toContainText(/Step \d/);

  await toggle.click();
  const log = panel.getByRole("log", { name: "Agent steps" });
  await expect(log).toBeVisible();

  // Steps arrive one by one while the run streams.
  const steps = log.getByRole("listitem");
  const seenWhileStreaming = await steps.count();
  await expect(steps).toHaveCount(3, { timeout: 15_000 });
  expect(seenWhileStreaming).toBeLessThan(3);

  await expect(steps.nth(0)).toContainText("Step 1 · Planning");
  await expect(steps.nth(1)).toContainText("Step 2 · Searching");
  await expect(steps.nth(2)).toContainText("Step 3 · Checking a claim");
  await expect(steps.nth(2)).toContainText("Confidence 81% · ready to answer");
  // The coordinator's colour.
  await expect(steps.nth(0).getByText("Coordinator", { exact: true })).toHaveClass(/slate/);
  await expect(steps.nth(0).locator("time")).toHaveText(/^\d\d:\d\d:\d\d$/);

  await waitForAnswer(page, "Large Language Models");
  await expect(panel.getByTestId("agent-headline")).toHaveText("3 steps · 81% confident");
});

test("each step expands to its full reasoning and details", async ({ page }) => {
  const panel = await startDeepResearch(page);
  await panel.getByText("Show agent reasoning").click(); // the label works too
  const step = panel.getByRole("log").getByRole("listitem").nth(2);
  await expect(step).toContainText("Checking a claim", { timeout: 15_000 });

  const reasoning = step.getByText(/scaling-law claim/);
  await expect(reasoning).toHaveClass(/line-clamp-2/);
  await step.getByRole("button", { name: "Show details for step 3" }).click();
  await expect(reasoning).not.toHaveClass(/line-clamp-2/);
  await expect(step).toContainText("Claim: Model quality improves predictably");
  await expect(step).toContainText("Sources: arxiv, wikipedia");
});

test("the choice to show reasoning is remembered", async ({ page }) => {
  let panel = await startDeepResearch(page);
  await panel.getByRole("switch", { name: "Show agent reasoning" }).click();
  await waitForAnswer(page, "Large Language Models");

  panel = await startDeepResearch(page);
  await expect(panel.getByRole("switch", { name: "Show agent reasoning" })).toBeChecked();
  await expect(panel.getByRole("log", { name: "Agent steps" })).toBeVisible();
});

test("standard research shows no agent panel", async ({ page }) => {
  await page.goto("/");
  await runResearch(page, "How do large language models work?");
  await waitForAnswer(page, "Large Language Models");
  await expect(page.getByRole("region", { name: "Agent reasoning" })).toHaveCount(0);
});
