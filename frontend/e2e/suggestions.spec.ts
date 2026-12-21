import { expect, test } from "@playwright/test";
import { addSessionCookie, waitForAnswer } from "./helpers";

/**
 * Day 27 with the mock data: the dashboard's suggestion cards, and "Research
 * now" opening the home page, which runs the suggested question.
 */
test.skip(!!process.env.E2E_BASE_URL, "uses the mock suggestions");

test.beforeEach(async ({ context, baseURL }) => {
  await addSessionCookie(context, baseURL!);
});

test("the dashboard lists suggestions with their kind, reasoning and question", async ({ page }) => {
  await page.goto("/dashboard");
  const section = page.getByRole("region", { name: "Suggested research" });
  await expect(section).toBeVisible();

  const cards = section.getByRole("listitem");
  await expect(cards).toHaveCount(4);
  for (const label of ["Needs an update", "Unfinished comparison", "Knowledge gap", "Trending"]) {
    await expect(section.getByText(label, { exact: true })).toBeVisible();
  }
  const compare = section.getByRole("listitem", { name: "Compare kafka and rabbitmq" });
  await expect(compare).toContainText("both come up as alternatives to");
  await expect(compare).toContainText("kafka vs rabbitmq: how do they compare");

  await compare.getByRole("button", { name: "Dismiss: Compare kafka and rabbitmq" }).click();
  await expect(cards).toHaveCount(3);
});

test("Research now runs the suggested question on the home page", async ({ page }) => {
  await page.goto("/dashboard");
  const card = page.getByRole("listitem", { name: "Explore vector clocks" });
  await card.getByRole("link", { name: "Research now" }).click();

  // The run starts, and the address no longer carries the suggestion, so a
  // reload doesn't run it again.
  await expect(page.getByRole("heading", { name: /vector clocks: how does it work/ })).toBeVisible();
  await expect(page).toHaveURL(/\/$/);
  await waitForAnswer(page, "Large Language Models");

  await page.reload();
  await expect(page.getByLabel("Research query")).toBeVisible();
  await expect(page.getByRole("region", { name: "Research results" })).toHaveCount(0);
});

test("the section scrolls into view from the bell's link", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 600 });
  await page.goto("/dashboard#suggestions");
  await expect(page.getByRole("region", { name: "Suggested research" })).toBeInViewport();
});
