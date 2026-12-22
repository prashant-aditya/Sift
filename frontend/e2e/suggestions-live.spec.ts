import { expect, test, type APIRequestContext } from "@playwright/test";
import {
  addSessionCookie,
  API_URL,
  signApiRequests,
  waitForResearchDone,
  watchApiProblems,
} from "./helpers";

/**
 * Day 27 against the real backend: the dashboard lists the account's
 * suggestions, and "Research now" runs one, which saves a session tagged
 * "proactive", marks the suggestion done and sends a bell notification.
 * Needs `E2E_BASE_URL` and `E2E_API_TOKEN`.
 */
const token = process.env.E2E_API_TOKEN;

test.skip(!process.env.E2E_BASE_URL || !token, "needs a real backend and a token");
test.describe.configure({ mode: "serial" });

interface SuggestionJson {
  id: string;
  type: string;
  title: string;
  status: string;
  session_id: string | null;
}

function api(request: APIRequestContext) {
  const headers = { Authorization: `Bearer ${token}` };
  return {
    get: (path: string) => request.get(`${API_URL}/api/v1${path}`, { headers }),
    post: (path: string, data?: unknown) => request.post(`${API_URL}/api/v1${path}`, { headers, data }),
  };
}

const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

let pending: SuggestionJson[] = [];

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("the dashboard shows the account's pending suggestions", async ({ page, request }) => {
  const res = await api(request).post("/suggestions/refresh");
  expect(res.status()).toBe(200);
  pending = (await res.json()) as SuggestionJson[];
  test.skip(pending.length === 0, "the test account has nothing to suggest");

  const problems = watchApiProblems(page);
  await page.goto("/dashboard");
  const section = page.getByRole("region", { name: "Suggested research" });
  await expect(section.getByRole("listitem")).toHaveCount(pending.length);
  for (const s of pending) {
    await expect(section.getByRole("listitem", { name: s.title })).toBeVisible();
  }
  expect(problems).toEqual([]);
});

test("Research now runs a suggestion, saves it and rings the bell", async ({ page, context, request }) => {
  test.skip(pending.length === 0, "no suggestion to run");
  test.setTimeout(240_000);
  // Quick depth, and without arXiv (often rate-limited), keeps the run short.
  await context.addInitScript(() => {
    window.localStorage.setItem(
      "sift:research-defaults",
      JSON.stringify({ depth: "quick", deselected: ["arxiv", "reddit"] }),
    );
  });
  const suggestion = pending[pending.length - 1];
  const problems = watchApiProblems(page);

  await page.goto("/dashboard");
  const card = page.getByRole("listitem", { name: suggestion.title });
  const execute = page.waitForResponse((r) => r.url().endsWith(`/suggestions/${suggestion.id}/execute`));
  await card.getByRole("link", { name: "Research now" }).click();
  expect((await execute).status()).toBe(200);
  await expect(page).toHaveURL(/\/$/);
  await waitForResearchDone(page, 200_000);

  // The backend marks it done and links the saved session.
  const done = (await (await api(request).get("/suggestions?status=executed")).json()) as SuggestionJson[];
  const executed = done.find((s) => s.id === suggestion.id);
  expect(executed?.session_id).toBeTruthy();
  const session = await (await api(request).get(`/sessions/${executed!.session_id}`)).json();
  expect(session.name).toBe(suggestion.title);
  expect(session.tags).toContain("proactive");

  // The sidebar picks up the new session with its "Suggested" badge.
  const sidebar = page.getByRole("complementary", { name: "Session sidebar" });
  const row = sidebar.getByRole("link", { name: new RegExp(escape(suggestion.title)) });
  await expect(row).toBeVisible();
  await expect(row.getByText("Suggested")).toBeVisible();

  // The bell says it's ready and opens the saved session.
  await page.getByRole("button", { name: /^Notifications/ }).click();
  await page.getByRole("menuitem", { name: new RegExp(`Suggested research is ready: ${escape(suggestion.title)}`) }).click();
  await expect(page).toHaveURL(new RegExp(`/session/${executed!.session_id}`));
  // Leaving before it has loaded would cancel the request and look like a failure.
  await expect(page.getByRole("heading", { level: 1, name: suggestion.title })).toBeVisible();

  // It no longer appears among the suggestions.
  await page.goto("/dashboard");
  const section = page.getByRole("region", { name: "Suggested research" });
  await expect(section.getByRole("heading", { name: "Suggested research" })).toBeVisible();
  await expect(section.getByRole("listitem", { name: suggestion.title })).toHaveCount(0);
  expect(problems).toEqual([]);
});
