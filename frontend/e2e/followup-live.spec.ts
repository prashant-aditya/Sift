import { expect, test } from "@playwright/test";
import { addSessionCookie, signApiRequests } from "./helpers";

/**
 * A follow-up that fails on the session page says so and offers a retry,
 * instead of leaving a stopped progress panel (found live in M7, when the
 * model's quota ran out mid-run). The backend reports such failures as an
 * SSE `error` event; this test sends one in place of the real stream.
 * Needs `E2E_BASE_URL` and `E2E_API_TOKEN` (a signed-in user with a session).
 */
test.skip(!process.env.E2E_BASE_URL || !process.env.E2E_API_TOKEN, "needs a real backend and a token");

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
  await signApiRequests(context);
});

test("a failed follow-up shows the error and retries the same question", async ({ page }) => {
  const asked: string[] = [];
  await page.route("**/research/*/followup", async (route) => {
    asked.push(JSON.parse(route.request().postData() ?? "{}").query);
    await route.fulfill({
      status: 200,
      headers: { "content-type": "text/event-stream" },
      body: 'event: error\ndata: {"message":"429 RESOURCE_EXHAUSTED"}\n\n',
    });
  });

  await page.goto("/library");
  const firstSession = page.locator('a[href^="/session/"]').first();
  await expect(firstSession).toBeVisible({ timeout: 30_000 });
  await firstSession.click();
  await expect(page).toHaveURL(/\/session\//);

  const input = page.getByRole("textbox", { name: "Follow-up question" });
  await input.fill("Which of these points has the strongest evidence?");
  await input.press("Enter");

  const alert = page.getByRole("alert").filter({ hasText: "Something went wrong" });
  await expect(alert).toBeVisible();
  await alert.getByRole("button", { name: "Show error details" }).click();
  await expect(alert).toContainText("429 RESOURCE_EXHAUSTED");

  await alert.getByRole("button", { name: "Try again" }).click();
  await expect.poll(() => asked).toEqual([
    "Which of these points has the strongest evidence?",
    "Which of these points has the strongest evidence?",
  ]);
  await expect(alert).toBeVisible();
});
