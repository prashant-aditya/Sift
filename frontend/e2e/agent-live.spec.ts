import { expect, test } from "@playwright/test";
import {
  addSessionCookie,
  runResearch,
  signApiRequests,
  waitForResearchDone,
  watchApiProblems,
} from "./helpers";

/**
 * Day 25 against the real backend: Deep research runs the ReAct agent, and
 * its steps reach the reasoning panel as they happen. Needs
 * `E2E_BASE_URL` and `E2E_API_TOKEN`.
 */
const live = Boolean(process.env.E2E_BASE_URL && process.env.E2E_API_TOKEN);

const QUESTIONS = [
  "How does SQLite WAL mode handle concurrent readers and writers?",
  "How does QUIC recover from packet loss without head-of-line blocking?",
  "How do Bloom filters trade memory for false positive rate?",
  "How does Linux io_uring reduce system call overhead?",
];

test.skip(!live, "needs a real backend and a token");

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("a Deep search streams the agent's steps and saves the run", async ({ page }) => {
  test.setTimeout(300_000);
  const problems = watchApiProblems(page);
  const question = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];

  await page.goto("/");
  await page.getByRole("radio", { name: "Deep" }).click();
  const request = page.waitForRequest((r) => r.url().endsWith("/api/v1/research"));
  await runResearch(page, question);
  expect(JSON.parse((await request).postData() ?? "{}")).toMatchObject({ depth: "deep" });

  const panel = page.getByRole("region", { name: "Agent reasoning" });
  await expect(panel).toBeVisible({ timeout: 60_000 });
  const toggle = panel.getByRole("switch", { name: "Show agent reasoning" });
  if (!(await toggle.isChecked())) await toggle.click();
  const steps = panel.getByRole("log", { name: "Agent steps" }).getByRole("listitem");

  // The first step shows up while the run is still going.
  await expect(steps.first()).toContainText(/Step 1 · /, { timeout: 60_000 });
  await expect(page.getByRole("button", { name: "New research" })).toBeDisabled();

  await waitForResearchDone(page, 240_000);
  await expect(panel.getByTestId("agent-headline")).toHaveText(/^(\d agents? · )?\d+ steps? · \d+% confident/);
  await expect(steps.first().locator("time")).toHaveText(/^\d\d:\d\d:\d\d$/);
  await expect(steps.first()).toContainText(/Confidence \d+%/);
  await expect(page.getByRole("region", { name: "Research results" })).not.toBeEmpty();

  expect(problems).toEqual([]);
});

test("a Deep follow-up on a saved session runs the agent too", async ({ page }) => {
  test.setTimeout(300_000);
  const problems = watchApiProblems(page);

  // Follow-ups on the session page use the default depth from Settings.
  await page.addInitScript(() =>
    localStorage.setItem("sift:research-defaults", JSON.stringify({ depth: "deep", deselected: [] })),
  );
  await page.goto("/library");
  const firstSession = page.locator('a[href^="/session/"]').first();
  await expect(firstSession).toBeVisible({ timeout: 30_000 });
  await firstSession.click();
  await expect(page).toHaveURL(/\/session\//);

  const input = page.getByRole("textbox", { name: "Follow-up question" });
  await expect(input).toHaveAttribute("placeholder", "Ask a follow-up question · Deep research");
  const request = page.waitForRequest((r) => r.url().includes("/followup"));
  await input.fill("Which of these points has the strongest evidence?");
  await input.press("Enter");
  expect(JSON.parse((await request).postData() ?? "{}")).toMatchObject({ depth: "deep" });

  const panel = page.getByRole("region", { name: "Agent reasoning" });
  await expect(panel).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("article", { name: "Follow-up answer" })).toBeVisible({ timeout: 240_000 });
  await expect(panel.getByTestId("agent-headline")).toHaveText(/^(\d agents? · )?\d+ steps? · \d+% confident/, {
    timeout: 240_000,
  });

  expect(problems).toEqual([]);
});
