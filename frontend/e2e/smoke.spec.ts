import { test, expect } from "@playwright/test";
import { addSessionCookie, runResearch, waitForAnswer } from "./helpers";

test("home streams a cited answer in mock mode", async ({ page }) => {
  test.skip(!!process.env.E2E_BASE_URL, "expects the canned mock answer");
  await page.goto("/");
  await runResearch(page, "How do large language models work?");

  await waitForAnswer(page, "Large Language Models");
  await expect(page.getByLabel("Citations panel")).toBeVisible();
});

test("protected pages redirect to login without a session", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/auth\/login\?redirect=%2Fdashboard/);
});

test("protected pages render with a session cookie", async ({
  page,
  context,
  baseURL,
}) => {
  await addSessionCookie(context, baseURL!);
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByText("Research activity", { exact: true })).toBeVisible();
});
