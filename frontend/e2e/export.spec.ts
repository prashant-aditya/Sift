import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { addSessionCookie, API_URL, signApiRequests, watchApiProblems } from "./helpers";

/**
 * Session and knowledge exports.
 * Mock mode: the API is unreachable, so each export shows an error toast.
 * Live (E2E_BASE_URL + E2E_API_TOKEN): real downloads from the backend.
 */
const live = Boolean(process.env.E2E_BASE_URL);

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

async function openExportMenu(page: Page) {
  await page.getByRole("button", { name: "Export session" }).click();
  return page.getByRole("menu");
}

test.describe("mock mode", () => {
  test.skip(live, "mock-only");

  test("export menu opens and reports an unreachable server", async ({ page }) => {
    await page.goto("/session/s-001");
    const menu = await openExportMenu(page);
    await expect(menu.getByRole("group", { name: "This session" })).toBeVisible();
    await expect(menu.getByRole("group", { name: "All your knowledge" })).toBeVisible();

    await menu.getByRole("menuitem", { name: "Export as Markdown" }).click();
    await expect(
      page.getByText("Markdown export failed: Couldn't reach the Sift server."),
    ).toBeVisible();
  });
});

test.describe("real backend", () => {
  test.skip(!live || !process.env.E2E_API_TOKEN, "needs a real backend and E2E_API_TOKEN");

  test("downloads Markdown, JSON and the Obsidian vault", async ({ page, request }) => {
    const problems = watchApiProblems(page);
    const sessions = await request.get(`${API_URL}/api/v1/sessions`, {
      headers: { authorization: `Bearer ${process.env.E2E_API_TOKEN}` },
    });
    const { data } = await sessions.json();
    // Sessions are named after their first question, so an "Untitled
    // session" has no answers yet (e.g. a run that failed): skip those.
    const session = data.find((s: { name: string }) => s.name !== "Untitled session");
    expect(session).toBeTruthy();

    await page.goto(`/session/${session.id}`);
    // The session title (h1); a turn heading can repeat it, since new
    // sessions are named after their first question.
    await expect(page.getByRole("heading", { level: 1, name: session.name })).toBeVisible();

    // Markdown
    let menu = await openExportMenu(page);
    let download = page.waitForEvent("download");
    await menu.getByRole("menuitem", { name: "Export as Markdown" }).click();
    const md = await download;
    expect(md.suggestedFilename()).toMatch(/\.md$/);
    const text = await readFile((await md.path())!, "utf8");
    expect(text.startsWith(`# ${session.name}`)).toBe(true);
    expect(text).toContain("## 1. ");
    await expect(page.getByText(`Downloaded ${md.suggestedFilename()}`)).toBeVisible();

    // JSON
    menu = await openExportMenu(page);
    download = page.waitForEvent("download");
    await menu.getByRole("menuitem", { name: "Export as JSON" }).click();
    const json = JSON.parse(await readFile((await (await download).path())!, "utf8"));
    expect(json.format).toBe("sift.session.v1");
    expect(json.session.id).toBe(session.id);
    expect(json.turns.length).toBeGreaterThan(0);

    // Obsidian vault (ZIP)
    menu = await openExportMenu(page);
    download = page.waitForEvent("download");
    await menu.getByRole("menuitem", { name: "Export to Obsidian" }).click();
    const zip = await readFile((await (await download).path())!);
    expect(zip.subarray(0, 2).toString()).toBe("PK");
    await expect(page.getByText("Downloaded sift-obsidian-vault.zip")).toBeVisible();

    expect(problems).toEqual([]);
  });
});
