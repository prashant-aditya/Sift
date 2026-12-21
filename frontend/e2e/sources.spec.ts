import { expect, test } from "@playwright/test";
import {
  addSessionCookie,
  runResearch,
  signApiRequests,
  waitForResearchDone,
  watchApiProblems,
} from "./helpers";

/**
 * Source chips and per-source progress.
 * Mock mode: the built-in list.  Live: GET /sources (plugins, unavailable
 * sources) and one terminal status per searched source.
 */
const live = Boolean(process.env.E2E_BASE_URL);
const sourcesGroup = "Sources";

/**
 * Real questions, picked at random so a run is usually a fresh (uncached)
 * search.  Avoids PostgreSQL MVCC and Kafka: knowledge-live.spec.ts filters
 * by those seeded sessions.
 */
const QUESTIONS = [
  "How does SQLite WAL mode differ from rollback journal mode?",
  "How do CRDTs merge concurrent edits without coordination?",
  "How does QUIC avoid head-of-line blocking compared to TCP?",
  "How does Raft elect a new leader after a node failure?",
  "What are the write trade-offs between B-trees and LSM-trees?",
  "How does Redis AOF persistence differ from RDB snapshots?",
];

// Live runs sign in like a real user (sessions, sidebar).  Anonymous pages
// still request /sessions; that 401 is fixed with the session work in M4.
test.beforeEach(async ({ context, baseURL }) => {
  if (!live) return;
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("mock mode lists the built-in sources", async ({ page }) => {
  test.skip(live, "mock-only");
  await page.goto("/");
  const chips = page
    .getByRole("group", { name: sourcesGroup })
    .getByRole("switch");
  await expect(chips).toHaveCount(5);
  await expect(
    page.getByRole("switch", { name: "Toggle Reddit source" }),
  ).not.toHaveAttribute("aria-disabled");
});

test("live sources: plugins, unavailable sources and per-source results", async ({
  page,
}) => {
  test.skip(!live, "needs a real backend");
  test.setTimeout(240_000);
  const problems = watchApiProblems(page);
  const listed = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/sources"),
  );

  await page.goto("/");
  const servers = (await (await listed).json()) as {
    name: string;
    display_name: string;
    available: boolean;
    kind: string;
  }[];
  const plugin = servers.find((s) => s.kind === "plugin");
  expect(plugin, "a plugin source (plugins/stackoverflow)").toBeTruthy();
  await expect(
    page.getByRole("switch", { name: `Toggle ${plugin!.display_name} source` }),
  ).toHaveAttribute("aria-checked", "true");

  for (const s of servers.filter((x) => !x.available)) {
    const chip = page
      .getByRole("group", { name: sourcesGroup })
      .getByRole("switch")
      .filter({
        hasText: s.name === "reddit" ? "Reddit" : s.display_name,
      });
    await expect(chip).toHaveAttribute("aria-disabled", "true");
    await expect(chip).toHaveAttribute("aria-checked", "false");
  }

  const question = QUESTIONS[Math.floor(Math.random() * QUESTIONS.length)];
  test.info().annotations.push({ type: "question", description: question });
  const research = page.waitForResponse((r) =>
    r.url().endsWith("/api/v1/research"),
  );
  await runResearch(page, question);
  const body = (await research).request().postDataJSON() as {
    sources: string[];
  };
  expect(body.sources).toEqual(
    servers.filter((s) => s.available).map((s) => s.name),
  );

  // Every searched source settles (done, error, or cached); none keeps spinning.
  const pills = page.getByRole("group", { name: "Source search statuses" });
  await expect(
    pills.getByRole("status", { name: /Searching|Waiting/ }),
  ).toHaveCount(0, {
    timeout: 150_000,
  });
  await waitForResearchDone(page);
  // Signed in: the new session is saved, and a toast says so, with a way to open it.
  const saved = page.locator("[data-sonner-toast]").filter({ hasText: "Saved to your library" });
  await expect(saved).toBeVisible();
  await expect(saved.getByRole("button", { name: "Open" })).toBeVisible();
  const fromCache = await pills
    .getByRole("status", { name: /From cache/ })
    .count();
  if (fromCache > 0) {
    // Asked within the cache window: the reused answer says so on every pill.
    await expect(pills.getByRole("status")).toHaveCount(fromCache);
  } else {
    const done = pills.getByRole("status", { name: /Done: \d+ results/ });
    expect(await done.count()).toBeGreaterThanOrEqual(2);
  }
  expect(problems).toEqual([]);
});

test("live: a repeated question is answered from cache and the pills say so", async ({
  page,
}) => {
  test.skip(!live, "needs a real backend");
  test.setTimeout(300_000);
  const problems = watchApiProblems(page);
  const question = "How do Bloom filters guarantee no false negatives?";
  const pills = page.getByRole("group", { name: "Source search statuses" });

  for (const run of ["first", "repeat"]) {
    await page.goto("/");
    await runResearch(page, question);
    await expect(
      pills.getByRole("status", { name: /Searching|Waiting/ }),
      `${run} run settles`,
    ).toHaveCount(0, {
      timeout: 150_000,
    });
    // Let the answer finish: the cache is written only after synthesis.
    await waitForResearchDone(page);
  }
  await expect(
    pills.getByRole("status", { name: /From cache/ }).first(),
  ).toBeVisible();
  await expect(pills.getByRole("status", { name: /Done:/ })).toHaveCount(0);
  await expect(
    page.getByRole("region", { name: "Research results" }),
  ).toContainText(/bloom/i);
  expect(problems).toEqual([]);
});
