import { expect, test, type APIRequestContext } from "@playwright/test";
import { addSessionCookie, API_URL, signApiRequests, watchApiProblems } from "./helpers";

/**
 * Phase 3 exit rows that need the real backend: schedules, dashboard,
 * notification bell and sharing.
 *
 *   E2E_BASE_URL=http://localhost:3000 E2E_API_TOKEN=<jwt> \
 *   E2E_VIEWER_TOKEN=<jwt for a second user> \
 *   E2E_EMPTY_TOKEN=<jwt for a user with no data> npx playwright test phase3-live
 *
 * Without the optional second and empty-account tokens, those tests are skipped.
 * The scheduled-run test waits for a real research run on the Celery worker
 * (`background` queue), so it can take a few minutes.
 */

const token = process.env.E2E_API_TOKEN;
const viewerToken = process.env.E2E_VIEWER_TOKEN;

test.skip(!process.env.E2E_BASE_URL || !token, "needs a real backend and E2E_API_TOKEN");

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

function api(request: APIRequestContext, bearer = token!) {
  const headers = { Authorization: `Bearer ${bearer}` };
  return {
    get: (path: string) => request.get(`${API_URL}/api/v1${path}`, { headers }),
    post: (path: string, data?: unknown) =>
      request.post(`${API_URL}/api/v1${path}`, { headers, data }),
    del: (path: string) => request.delete(`${API_URL}/api/v1${path}`, { headers }),
  };
}

test.describe("schedules (Phase 3 exit: scheduled research)", () => {
  test("create, pause, resume and delete from the schedules page", async ({ page }) => {
    const problems = watchApiProblems(page);
    const topic = `e2e-topic-${Date.now()}`;

    await page.goto("/settings/schedules");
    await expect(page.getByRole("heading", { name: "Scheduled research", level: 1 })).toBeVisible();

    await page.getByLabel("Question").fill("Latest developments in {topic}");
    await page.getByLabel("Topics").fill(topic);
    await page.getByRole("button", { name: "Create schedule" }).click();
    await expect(page.getByText("Select at least one source")).toBeVisible();
    await page.getByRole("checkbox", { name: "HackerNews source" }).check();
    await page.getByRole("checkbox", { name: "Wikipedia source" }).check();
    await page.getByRole("button", { name: "Create schedule" }).click();
    await expect(page.getByText("Schedule created")).toBeVisible();

    const item = page
      .getByRole("list", { name: "Your schedules" })
      .getByRole("listitem")
      .filter({ hasText: topic });
    await expect(item).toBeVisible();
    await expect(item).toContainText("Never");

    // Edit: add a second topic and switch to weekly.
    await item.getByRole("button", { name: "Edit schedule" }).click();
    const dialog = page.getByRole("dialog", { name: "Edit schedule" });
    await dialog.getByLabel("Topics").fill(`${topic}, e2e-second`);
    await dialog.getByRole("radio", { name: "Weekly" }).click();
    await dialog.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Schedule saved")).toBeVisible();
    await expect(dialog).toBeHidden();
    await expect(item).toContainText("e2e-second");
    await expect(item).toContainText("weekly");

    await item.getByRole("switch", { name: "Pause schedule" }).click();
    await expect(item).toContainText("Paused");
    await item.getByRole("switch", { name: "Resume schedule" }).click();
    await expect(item).not.toContainText("Paused");

    page.once("dialog", (d) => void d.accept());
    await item.getByRole("button", { name: "Delete schedule" }).click();
    await expect(page.getByText("Schedule deleted")).toBeVisible();
    await expect(item).toHaveCount(0);

    expect(problems).toEqual([]);
  });

  test("a run creates a tagged session and a bell notification that opens it", async ({
    page,
    request,
  }) => {
    test.setTimeout(420_000);
    const client = api(request);
    const topic = `WebAssembly ${Date.now()}`;

    const created = await client.post("/schedules", {
      query_template: "Latest developments in {topic}",
      topics: [topic],
      frequency: "weekly",
      sources: ["hackernews", "wikipedia"],
      depth: "quick",
    });
    expect(created.status()).toBe(201);
    const schedule = await created.json();

    try {
      const run = await client.post(`/schedules/${schedule.id}/run`);
      expect(run.status()).toBe(202);

      let notification: { id: string; title: string; session_id: string | null } | undefined;
      await expect
        .poll(
          async () => {
            const res = await client.get("/notifications?limit=20");
            const list = (await res.json()) as Array<typeof notification & { body: string }>;
            notification = list.find((n) => n!.body.includes(topic));
            return Boolean(notification);
          },
          { timeout: 400_000, intervals: [5_000] },
        )
        .toBe(true);
      expect(notification!.title).toMatch(/briefing/i);
      expect(notification!.session_id).toBeTruthy();

      const problems = watchApiProblems(page);
      await page.goto("/");
      await page.getByRole("button", { name: /^Notifications/ }).click();
      await page.getByRole("menuitem", { name: new RegExp(topic) }).click();
      await expect(page).toHaveURL(new RegExp(`/session/${notification!.session_id}`));
      await expect(page.getByRole("heading", { level: 1 })).toBeVisible();

      const sidebar = page.getByRole("complementary", { name: "Session sidebar" });
      await expect(sidebar.getByText("Scheduled").first()).toBeVisible();
      expect(problems).toEqual([]);
    } finally {
      await client.del(`/schedules/${schedule.id}`);
    }
  });
});

test.describe("notification bell (Phase 3 exit)", () => {
  test("mark all as read clears the unread count", async ({ page, request }) => {
    const res = await api(request).get("/notifications?unread=true");
    test.skip((await res.json()).length === 0, "no unread notifications to clear");

    await page.goto("/");
    const bell = page.getByRole("button", { name: /^Notifications/ });
    await expect(bell).toHaveAccessibleName(/unread/);
    await bell.click();
    await page.getByRole("menuitem", { name: "Mark all as read" }).click();
    await page.keyboard.press("Escape");
    await expect(bell).toHaveAccessibleName("Notifications");
  });
});

test.describe("dashboard (Phase 3 exit: analytics)", () => {
  test("shows the account's real activity", async ({ page, request }) => {
    const problems = watchApiProblems(page);
    const analytics = await (await api(request).get("/analytics")).json();

    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: "Dashboard", level: 1 })).toBeVisible();
    if (analytics.total_queries === 0) {
      await expect(page.getByText("No research yet")).toBeVisible();
      return;
    }
    const main = page.getByRole("main");
    // Stat tiles: cache stats and knowledge stats.
    for (const label of ["Researches", "Sessions", "Knowledge graph", "Cache hit rate"]) {
      await expect(main.getByText(label, { exact: true })).toBeVisible();
    }
    for (const title of ["Research activity", "Source health", "Recent sessions", "Top entities"]) {
      await expect(main.getByRole("heading", { name: title, level: 2 })).toBeVisible();
    }
    await expect(page.getByText("Couldn't load analytics")).toHaveCount(0);
    expect(problems).toEqual([]);
  });
});

test.describe("sharing (Phase 3 exit: collaboration)", () => {
  test("a viewer opens the link read-only and appears under People with access", async ({
    page,
    browser,
    baseURL,
    request,
  }) => {
    test.skip(!viewerToken, "needs E2E_VIEWER_TOKEN for a second user");
    const list = await (await api(request).get("/sessions?per_page=5")).json();
    const session = list.data.find((s: { role?: string }) => (s.role ?? "owner") === "owner");
    test.skip(!session, "the test user owns no sessions");

    // Owner: create a viewer link.
    await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.goto(`/session/${session.id}`);
    await page.getByRole("button", { name: "Share session" }).click();
    await page.getByRole("button", { name: /Generate Link/ }).click();
    const field = page.getByRole("textbox", { name: "Share link" });
    await expect(field).toHaveValue(/\?share=/);
    const url = await field.inputValue();
    await page.getByRole("button", { name: "Copy link" }).click();
    await expect(page.getByText("Link copied")).toBeVisible();

    // Viewer: a second, separately signed-in browser.
    const viewer = await browser.newContext({ baseURL });
    await addSessionCookie(viewer, baseURL!, viewerToken);
    const viewerPage = await viewer.newPage();
    const problems = watchApiProblems(viewerPage);
    await viewerPage.goto(new URL(url).pathname + new URL(url).search);
    await expect(viewerPage.getByText(/Shared with you · viewer/)).toBeVisible();
    await expect(viewerPage.getByRole("note")).toBeVisible();
    await expect(viewerPage.getByRole("button", { name: "Share session" })).toHaveCount(0);
    // The joined session is listed in the viewer's sidebar, marked Shared, with no archive.
    const sidebarItem = viewerPage
      .getByRole("complementary", { name: "Session sidebar" })
      .getByRole("listitem")
      .filter({ has: viewerPage.locator(`a[href="/session/${session.id}"]`) });
    await expect(sidebarItem).toContainText("Shared");
    await expect(sidebarItem.getByRole("button", { name: /^Archive/ })).toHaveCount(0);
    expect(problems).toEqual([]);
    await viewer.close();

    // Owner: the viewer is now listed, and can be removed.
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Share session" }).click();
    const people = page.getByRole("list", { name: "People with access" });
    await expect(people).toContainText("viewer");
    const remove = people.getByRole("button", { name: /^Remove / }).last();
    await remove.click();
    await page.getByRole("button", { name: /Turn off links/ }).click();
    await expect(page.getByText("Share links turned off")).toBeVisible();
  });
});

test.describe("empty states (Day 27: EmptyState on every page with no data)", () => {
  test("a new account sees an empty state instead of blank or sample data", async ({
    browser,
    baseURL,
  }) => {
    const emptyToken = process.env.E2E_EMPTY_TOKEN;
    test.skip(!emptyToken, "needs E2E_EMPTY_TOKEN for a user with no data");
    const context = await browser.newContext({ baseURL });
    await addSessionCookie(context, baseURL!, emptyToken);
    const page = await context.newPage();
    await page.setViewportSize({ width: 1280, height: 800 });
    const problems = watchApiProblems(page);

    await page.goto("/dashboard");
    await expect(page.getByRole("status").filter({ hasText: "No research yet" }).first()).toBeVisible();
    const sidebar = page.getByRole("complementary", { name: "Session sidebar" });
    await expect(sidebar.getByRole("status").filter({ hasText: "No research yet" })).toBeVisible();

    await page.goto("/settings/schedules");
    await expect(page.getByRole("status").filter({ hasText: "No schedules yet" })).toBeVisible();

    await page.goto("/knowledge");
    await expect(
      page.getByRole("status").filter({ hasText: "Start researching to build your knowledge graph" }),
    ).toBeVisible();

    expect(problems).toEqual([]);
    await context.close();
  });
});
