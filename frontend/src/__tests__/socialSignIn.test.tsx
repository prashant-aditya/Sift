import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { signInWithOAuth, exchangeCodeForSession, cookieJar } = vi.hoisted(() => {
  process.env.NEXT_PUBLIC_SUPABASE_URL = "https://ref.supabase.co/";
  process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY = "anon";
  return {
    signInWithOAuth: vi.fn(),
    exchangeCodeForSession: vi.fn(),
    cookieJar: { get: vi.fn(), delete: vi.fn(), getAll: () => [], set: vi.fn() },
  };
});

vi.mock("@supabase/ssr", () => ({
  createBrowserClient: () => ({
    auth: {
      signInWithOAuth,
      getSession: async () => ({ data: { session: null } }),
      onAuthStateChange: () => ({ data: { subscription: { unsubscribe: () => {} } } }),
    },
  }),
  createServerClient: () => ({ auth: { exchangeCodeForSession } }),
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(window.location.search),
}));
vi.mock("next/headers", () => ({ cookies: async () => cookieJar }));

import { NextRequest } from "next/server";
import { GET } from "@/app/auth/callback/route";
import { LoginForm } from "@/components/auth/LoginForm";
import { SignupForm } from "@/components/auth/SignupForm";
import { proxy } from "@/proxy";

const settings = (external: Record<string, boolean>) =>
  vi.fn(async () => new Response(JSON.stringify({ external })));
const button = (name: string) => screen.getByRole("button", { name: `Continue with ${name}` });

let writtenCookies: string[];

beforeEach(() => {
  signInWithOAuth.mockResolvedValue({ error: null });
  vi.stubGlobal("fetch", settings({ google: true, github: true }));
  writtenCookies = [];
  vi.spyOn(document, "cookie", "set").mockImplementation((value) => void writtenCookies.push(value));
  window.history.replaceState(null, "", "/auth/login");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  signInWithOAuth.mockReset();
  exchangeCodeForSession.mockReset();
  cookieJar.get.mockReset();
  cookieJar.delete.mockReset();
});

describe.each([
  ["sign in", LoginForm],
  ["sign up", SignupForm],
])("social buttons on the %s form", (_name, Form) => {
  it.each([
    ["Google", "google"],
    ["GitHub", "github"],
  ])("%s starts its own sign-in and locks both buttons", async (label, provider) => {
    render(<Form />);
    fireEvent.click(button(label));
    await waitFor(() => expect(signInWithOAuth).toHaveBeenCalledTimes(1));
    expect(signInWithOAuth).toHaveBeenCalledWith({
      provider,
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    expect(button("Google")).toBeDisabled();
    expect(button("GitHub")).toBeDisabled();
  });

  it("says so, and stays on the page, when the provider is switched off", async () => {
    vi.stubGlobal("fetch", settings({ google: false, github: true }));
    render(<Form />);
    fireEvent.click(button("Google"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Google sign-in isn't available yet.");
    expect(signInWithOAuth).not.toHaveBeenCalled();
    expect(button("Google")).toBeEnabled();
  });
});

describe("social sign-in", () => {
  it("still goes ahead when the provider list can't be read", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("offline")));
    render(<LoginForm />);
    fireEvent.click(button("Google"));
    await waitFor(() => expect(signInWithOAuth).toHaveBeenCalled());
  });

  it("shows an error from Supabase and unlocks the buttons", async () => {
    signInWithOAuth.mockResolvedValue({ error: { message: "Too many requests" } });
    render(<LoginForm />);
    fireEvent.click(button("GitHub"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests");
    expect(button("GitHub")).toBeEnabled();
  });

  it.each([
    ["/library", "%2Flibrary", "600"],
    ["https://evil.com", "%2F", "0"],
  ])("remembers where to return for ?redirect=%s", async (redirect, value, maxAge) => {
    window.history.replaceState(null, "", `/auth/login?redirect=${encodeURIComponent(redirect)}`);
    render(<LoginForm />);
    fireEvent.click(button("Google"));
    await waitFor(() => expect(signInWithOAuth).toHaveBeenCalled());
    expect(writtenCookies).toEqual([
      `sift-auth-next=${value}; path=/auth/callback; max-age=${maxAge}; samesite=lax`,
    ]);
  });

  it("unlocks the buttons when Back restores the page", async () => {
    render(<LoginForm />);
    fireEvent.click(button("Google"));
    await waitFor(() => expect(signInWithOAuth).toHaveBeenCalled());
    fireEvent(window, new PageTransitionEvent("pageshow", { persisted: true }));
    expect(button("Google")).toBeEnabled();
  });

  it("explains a sign-in that didn't finish, without repeating the address bar", async () => {
    window.history.replaceState(null, "", "/auth/login?error=Call+0800+EVIL");
    render(<LoginForm />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/^We couldn't finish signing you in\. Please try again\.$/);
  });
});

describe("the sign-in callback", () => {
  // Paths only: behind a proxy the request's own address isn't the visitor's.
  const visit = async (query: string) =>
    (await GET(new Request(`https://sift.test/auth/callback${query}`))).headers.get("location");

  it("returns to the remembered page and forgets it", async () => {
    exchangeCodeForSession.mockResolvedValue({ error: null });
    cookieJar.get.mockReturnValue({ value: "/library" });
    expect(await visit("?code=abc")).toBe("/library");
    expect(cookieJar.delete).toHaveBeenCalledWith({ name: "sift-auth-next", path: "/auth/callback" });
  });

  it("goes home without a remembered page, or with one on another site", async () => {
    exchangeCodeForSession.mockResolvedValue({ error: null });
    expect(await visit("?code=abc")).toBe("/");
    cookieJar.get.mockReturnValue({ value: "//evil.com" });
    expect(await visit("?code=abc")).toBe("/");
  });

  it("goes back to sign-in, keeping the page, when the visitor cancels", async () => {
    cookieJar.get.mockReturnValue({ value: "/library" });
    expect(await visit("?error=access_denied")).toBe(
      "/auth/login?error=auth_callback_failed&redirect=%2Flibrary",
    );
  });

  it("goes back to sign-in when Supabase refuses the code", async () => {
    exchangeCodeForSession.mockResolvedValue({ error: { message: "expired" } });
    expect(await visit("?code=old")).toBe("/auth/login?error=auth_callback_failed");
  });
});

describe("switching between the two forms", () => {
  it.each([
    [LoginForm, "Create an account", "/auth/signup"],
    [SignupForm, "Sign in", "/auth/login"],
  ])("keeps the page to return to", async (Form, name, href) => {
    window.history.replaceState(null, "", "/auth/any?redirect=%2Flibrary");
    render(<Form />);
    expect(await screen.findByRole("link", { name })).toHaveAttribute("href", `${href}?redirect=%2Flibrary`);
  });

  it("adds nothing when there is no page to return to", async () => {
    render(<LoginForm />);
    expect(await screen.findByRole("link", { name: "Create an account" })).toHaveAttribute("href", "/auth/signup");
  });
});

describe("pages that need an account", () => {
  const open = (cookie: string) =>
    proxy(new NextRequest("https://sift.test/library", { headers: { cookie } })).headers.get("location");

  it("send a visitor who cancelled at Google to sign in", () => {
    expect(open("sb-ref-auth-token-code-verifier=x")).toBe("https://sift.test/auth/login?redirect=%2Flibrary");
  });

  it.each(["sb-ref-auth-token=x", "sb-ref-auth-token.0=x"])("open with the session cookie %s", (cookie) => {
    expect(open(cookie)).toBeNull();
  });
});
