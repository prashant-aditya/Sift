import { expect, test, type APIRequestContext } from "@playwright/test";
import {
  addSessionCookie,
  API_URL,
  runResearch,
  signApiRequests,
  waitForResearchDone,
  watchApiProblems,
} from "./helpers";

/**
 * Day 26 against the real backend: a Deep comparison sends specialist
 * agents, the backend saves their trace with the turn, and the trace opens
 * from the answer, from the session page and in a shared viewer's browser.
 * Needs `E2E_BASE_URL` and `E2E_API_TOKEN`; the viewer test also needs
 * `E2E_VIEWER_TOKEN` (a second user).
 */
const token = process.env.E2E_API_TOKEN;
const viewerToken = process.env.E2E_VIEWER_TOKEN;

test.skip(!process.env.E2E_BASE_URL || !token, "needs a real backend and a token");
test.describe.configure({ mode: "serial" });

const QUESTIONS = [
  "Compare Raft vs Paxos for leader election in practice",
  "Compare B-trees vs LSM trees for write-heavy workloads",
  "gRPC vs REST for internal microservice calls: which holds up better in production?",
];
const QUESTION = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];

interface TraceJson {
  session_id: string;
  turn_id: string;
  traces: { agent_type: string; iterations: unknown[] }[];
}

// Filled in by the first test, used by the others.
let saved: { sessionId: string; turnId: string } | null = null;

function api(request: APIRequestContext) {
  const headers = { Authorization: `Bearer ${token}` };
  return {
    post: (path: string, data?: unknown) => request.post(`${API_URL}/api/v1${path}`, { headers, data }),
    del: (path: string) => request.delete(`${API_URL}/api/v1${path}`, { headers }),
  };
}

const isTraceCall = (url: string) => /\/sessions\/[^/]+\/turns\/[^/]+\/trace$/.test(url);

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("a Deep comparison saves a team trace that opens from the answer", async ({ page }) => {
  test.setTimeout(300_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  const problems = watchApiProblems(page);

  await page.goto("/");
  await page.getByRole("radiogroup", { name: "Research depth" }).getByRole("radio", { name: "Deep" }).click();
  await runResearch(page, QUESTION);
  const panel = page.getByRole("region", { name: "Agent reasoning" });
  await expect(panel).toBeVisible({ timeout: 60_000 });
  await waitForResearchDone(page, 240_000);
  await expect(panel.getByTestId("agent-headline")).toHaveText(/^\d agents · \d+ steps · \d+% confident/);

  // The button loads the saved trace from the API, not the live events.
  const response = page.waitForResponse((r) => isTraceCall(r.url()));
  await page.getByRole("button", { name: "View agent trace" }).click();
  const res = await response;
  expect(res.status()).toBe(200);
  const trace = (await res.json()) as TraceJson;
  saved = { sessionId: trace.session_id, turnId: trace.turn_id };

  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet).toContainText(`How the agents researched: ${QUESTION}`);
  const decision = sheet.getByRole("region", { name: "Decision" });
  await expect(decision).toContainText("Coordinator sent");
  expect(await decision.getByRole("list", { name: "Agents dispatched" }).getByRole("listitem").count()).toBeGreaterThanOrEqual(2);
  for (const agent of ["Coordinator", "Academic", "Practitioner"]) {
    await expect(sheet.getByRole("region", { name: `${agent} agent` })).toBeVisible();
  }
  // One timeline step per saved iteration.
  const iterations = trace.traces.reduce((n, t) => n + t.iterations.length, 0);
  await expect(sheet.getByTestId("trace-step")).toHaveCount(iterations);
  await expect(sheet.getByLabel(/^Confidence \d+% to \d+%$/).first()).toBeVisible();

  // A step's source chip highlights that citation: its marker in the answer,
  // or its evidence card when the answer lists the source without citing it.
  const answer = page.getByRole("article", { name: "Answer" });
  const cited = new Set(
    await answer.locator("[data-citation-id]").evaluateAll((els) => els.map((e) => e.getAttribute("data-citation-id"))),
  );
  const chips = sheet.getByRole("button", { name: /^Highlight source \d+:/ });
  await expect(chips.first()).toBeVisible();
  const labels = await chips.evaluateAll((els) => els.map((e) => e.getAttribute("aria-label") ?? ""));
  const ids = labels.map((l) => l.match(/^Highlight source (\d+):/)![1]);
  const inline = ids.findIndex((id) => cited.has(id));
  const pick = inline >= 0 ? inline : 0;
  await chips.nth(pick).click();
  await expect(sheet).toBeHidden();
  const target =
    inline >= 0
      ? answer.locator(`[data-citation-id="${ids[pick]}"]`).first()
      : page.locator(`#source-${ids[pick]} button`);
  await expect(target).toBeFocused();
  await expect(target).toBeInViewport();
  await expect(page.locator(`#source-${ids[pick]} button`)).toHaveAttribute("aria-pressed", "true");

  expect(problems).toEqual([]);
});

test("the saved turn opens its trace on the session page", async ({ page }) => {
  test.skip(!saved, "needs the session from the first test");
  const problems = watchApiProblems(page);

  await page.goto(`/session/${saved!.sessionId}`);
  const turn = page.locator(`section[aria-labelledby="turn-${saved!.turnId}"]`);
  const response = page.waitForResponse((r) => isTraceCall(r.url()));
  await turn.getByRole("button", { name: "View agent trace" }).click();
  expect((await response).status()).toBe(200);
  const sheet = page.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet.getByRole("region", { name: "Decision" })).toContainText("Coordinator sent");
  await expect(sheet.getByRole("region", { name: "Academic agent" })).toBeVisible();

  // Closing it returns focus to the button.
  await page.keyboard.press("Escape");
  await expect(turn.getByRole("button", { name: "View agent trace" })).toBeFocused();
  expect(problems).toEqual([]);
});

test("someone the session is shared with can open the trace", async ({ browser, baseURL, request }) => {
  test.skip(!viewerToken, "needs E2E_VIEWER_TOKEN for a second user");
  test.skip(!saved, "needs the session from the first test");
  const link = await api(request).post(`/sessions/${saved!.sessionId}/share`, { role: "viewer" });
  expect(link.status()).toBe(200);
  const { token: shareToken } = (await link.json()) as { token: string };

  const viewer = await browser.newContext({ baseURL });
  await addSessionCookie(viewer, baseURL!, viewerToken);
  const viewerPage = await viewer.newPage();
  const problems = watchApiProblems(viewerPage);
  await viewerPage.goto(`/session/${saved!.sessionId}?share=${shareToken}`);
  await expect(viewerPage.getByText(/Shared with you · viewer/)).toBeVisible();

  const turn = viewerPage.locator(`section[aria-labelledby="turn-${saved!.turnId}"]`);
  await turn.getByRole("button", { name: "View agent trace" }).click();
  const sheet = viewerPage.getByRole("dialog", { name: "Agent trace" });
  await expect(sheet.getByRole("region", { name: "Practitioner agent" })).toBeVisible();
  expect(problems).toEqual([]);
  await viewer.close();

  expect((await api(request).del(`/sessions/${saved!.sessionId}/share`)).status()).toBe(204);
});
