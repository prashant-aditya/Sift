import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, type BrowserContext, type Page } from "@playwright/test";

/** Reads a setting from the environment, else from the frontend's .env files. */
function frontendSetting(name: string): string {
  const fromEnv = process.env[name];
  if (fromEnv !== undefined) return fromEnv;
  for (const file of [".env.local", ".env"]) {
    try {
      const line = readFileSync(join(__dirname, "..", file), "utf8")
        .split(/\r?\n/)
        .find((l) => l.startsWith(`${name}=`));
      if (line) return line.slice(name.length + 1).trim().replace(/^["']|["']$/g, "");
    } catch {
      // file not present
    }
  }
  return "";
}

/** Decodes a JWT's claims without verifying it (the backend does that). */
function jwtClaims(token: string): { sub?: string; exp?: number; email?: string } {
  return JSON.parse(Buffer.from(token.split(".")[1] ?? "", "base64url").toString("utf8"));
}

/**
 * A Supabase browser session for `token` (default `$E2E_API_TOKEN`), in the cookie format
 * `@supabase/ssr` reads (`sb-<project>-auth-token`, `base64-` + JSON). With
 * real Supabase keys configured, the app then signs in exactly as it does for
 * a real user and sends the token on its own API calls. Returns null when
 * there is no token or no Supabase URL (mock mode).
 */
function supabaseSessionCookie(baseURL: string, token = process.env.E2E_API_TOKEN) {
  const supabaseUrl = process.env.E2E_BASE_URL ? frontendSetting("NEXT_PUBLIC_SUPABASE_URL") : "";
  if (!token || !supabaseUrl) return null;

  const {
    sub = "e2e-user",
    exp = Math.floor(Date.now() / 1000) + 3600,
    email = "e2e@example.test",
  } = jwtClaims(token);
  const session = {
    access_token: token,
    token_type: "bearer",
    expires_in: exp - Math.floor(Date.now() / 1000),
    expires_at: exp,
    refresh_token: "e2e-refresh-token",
    user: {
      id: sub,
      aud: "authenticated",
      role: "authenticated",
      email,
      app_metadata: { provider: "email", providers: ["email"] },
      user_metadata: {},
      identities: [],
      created_at: new Date(0).toISOString(),
    },
  };
  const projectRef = new URL(supabaseUrl).hostname.split(".")[0];
  return {
    name: `sb-${projectRef}-auth-token`,
    value: `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`,
    url: baseURL,
  };
}

/**
 * Signs the browser in for a test.
 * - Always: a plain `sb-*-auth-token` cookie, which is all `src/proxy.ts`
 *   checks before rendering a protected route.
 * - Live runs with a token (`E2E_API_TOKEN` unless another is passed) and
 *   Supabase configured: a real-format Supabase session carrying that token,
 *   so `useAuth` sees a signed-in user.
 */
export async function addSessionCookie(context: BrowserContext, baseURL: string, token?: string) {
  const session = supabaseSessionCookie(baseURL, token);
  await context.addCookies([
    { name: "sb-e2e-auth-token", value: "e2e", url: baseURL },
    ...(session ? [session] : []),
  ]);
}

export async function runResearch(page: Page, query: string) {
  await page.getByLabel("Research query").fill(query);
  await page.getByRole("button", { name: "Research", exact: true }).click();
}

export async function waitForAnswer(page: Page, text: string) {
  await expect(
    page.getByRole("region", { name: "Research results" }),
  ).toContainText(text, { timeout: 30_000 });
}

/** Waits until a research run has finished streaming (the form is usable again). */
export async function waitForResearchDone(page: Page, timeout = 150_000) {
  await expect(page.getByRole("button", { name: "Research", exact: true })).toBeEnabled({ timeout });
  await expect(page.getByRole("region", { name: "Research results" })).toBeVisible();
}

export const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

/**
 * Real-backend runs: adds `Authorization: Bearer $E2E_API_TOKEN` to every API
 * call, standing in for a Supabase login. The token is an HS256 JWT with a
 * `sub` claim, signed with the backend's SUPABASE_JWT_SECRET.
 */
export async function signApiRequests(context: BrowserContext) {
  const token = process.env.E2E_API_TOKEN;
  if (!token) return;
  await context.route(`${API_URL}/**`, async (route) => {
    await route.continue({
      headers: { ...route.request().headers(), authorization: `Bearer ${token}` },
    });
  });
}

/** Collects failed API calls and CORS/network errors; a live run expects none. */
export function watchApiProblems(page: Page): string[] {
  const problems: string[] = [];
  page.on("response", (res) => {
    if (res.url().startsWith(API_URL) && res.status() >= 400) {
      problems.push(`${res.status()} ${res.request().method()} ${res.url()}`);
    }
  });
  page.on("requestfailed", (req) => {
    if (req.url().startsWith(API_URL)) problems.push(`failed ${req.url()}: ${req.failure()?.errorText}`);
  });
  page.on("console", (msg) => {
    if (msg.type() === "error" && /CORS|Failed to fetch/i.test(msg.text())) problems.push(msg.text());
  });
  return problems;
}
