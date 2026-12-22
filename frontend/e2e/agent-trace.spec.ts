import { test, expect, type Page } from "@playwright/test";
import { addSessionCookie, runResearch, waitForAnswer, waitForResearchDone } from "./helpers";

/**
 * Day 26: the agent trace after Deep research (mock stream and mock trace).
 * Live runs are in agent-trace-live.spec.ts.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock agent stream");

const COMPARISON = "Transformers vs RNNs for machine translation";

async function deepResearch(page: Page, question: string) {
  await page.goto("/");
  await page.getByRole("radiogroup", { name: "Research depth" }).getByRole("radio", { name: "Deep" }).click();
  await runResearch(page, question);
  await waitForAnswer(page, "Large Language Models");
  await waitForResearchDone(page, 30_000);
}

test("a Deep comparison sends specialists, and the trace shows every step", async ({ page }) => {
  await deepResearch(page, COMPARISON);
  const panel = page.getByRole("region", { name: "Agent reasoning" });
  await expect(panel.getByTestId("agent-headline")).toHaveText("3 agents · 5 steps · 79% confident");

  await page.getByRole("button", { name: "View agent trace" }).click();
  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText(`How the agents researched: ${COMPARISON}`);

  // The decision tree: who was sent, and why.
  const decision = sheet.getByRole("region", { name: "Decision" });
  await expect(decision).toContainText("Coordinator sent Academic, Practitioner and Fact-checker");
  await expect(decision.getByRole("list", { name: "Agents dispatched" }).getByRole("listitem")).toHaveCount(3);

  // Every iteration of every agent, in a timeline.
  for (const agent of ["Coordinator", "Academic", "Practitioner", "Fact-checker"]) {
    await expect(sheet.getByRole("region", { name: `${agent} agent` })).toBeVisible();
  }
  await expect(sheet.getByTestId("trace-step")).toHaveCount(5);
  const academic = sheet.getByRole("region", { name: "Academic agent" });
  await expect(academic.getByTestId("trace-step")).toContainText("Step 1 · Searching");
  await expect(academic.getByLabel("Confidence 0% to 78%")).toBeVisible();

  // Each step expands to its details.
  const factcheck = sheet.getByRole("region", { name: "Fact-checker agent" });
  await factcheck.getByRole("button", { name: "Show details for Fact-checker step 1" }).click();
  await expect(factcheck).toContainText("From: Academic agent");
  await expect(factcheck).toContainText("Claim: Transformers reach lower perplexity");
});

test("picking a step's citation highlights it in the answer", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await deepResearch(page, COMPARISON);
  await page.getByRole("button", { name: "View agent trace" }).click();
  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await sheet
    .getByRole("region", { name: "Academic agent" })
    .getByRole("button", { name: /^Highlight source 3:/ })
    .click();

  await expect(sheet).toBeHidden();
  const answer = page.getByRole("article", { name: "Answer" });
  const marker = answer.locator('[data-citation-id="3"]').first();
  await expect(marker).toHaveClass(/bg-primary /);
  await expect(marker).toBeFocused();
  await expect(marker).toBeInViewport();
});

test("a focused question is traced as the coordinator alone", async ({ page }) => {
  await deepResearch(page, "How do large language models work?");
  await page.getByRole("button", { name: "View agent trace" }).click();
  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet.getByRole("region", { name: "Decision" })).toContainText("Coordinator researched it alone");
  await expect(sheet.getByTestId("trace-step")).toHaveCount(3);
});

test("Standard research has no agent trace", async ({ page }) => {
  await page.goto("/");
  await runResearch(page, COMPARISON);
  await waitForAnswer(page, "Large Language Models");
  await waitForResearchDone(page, 30_000);
  await expect(page.getByRole("button", { name: "View agent trace" })).toHaveCount(0);
});

test("saved answers with a trace offer it on the session page", async ({ page, context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await page.goto("/session/s-001");
  const first = page.getByRole("region", { name: "How do transformer architectures work?" });
  const second = page.getByRole("region", { name: "What are the limitations of transformers?" });
  await expect(first.getByRole("button", { name: "View agent trace" })).toBeVisible();
  await expect(second.getByRole("button", { name: "View agent trace" })).toHaveCount(0);

  await first.getByRole("button", { name: "View agent trace" }).click();
  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet).toContainText("How the agents researched: How do transformer architectures work?");
  await expect(sheet.getByTestId("trace-step")).toHaveCount(5);
  await sheet.getByRole("region", { name: "Practitioner agent" }).getByRole("button", { name: /^Highlight source 2:/ }).click();
  await expect(sheet).toBeHidden();
  const marker = first.locator('[data-citation-id="2"]').first();
  await expect(marker).toHaveClass(/bg-primary /);
  await expect(marker).toBeFocused();
});
