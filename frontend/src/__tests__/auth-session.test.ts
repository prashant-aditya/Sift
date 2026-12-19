import { describe, it, expect, vi, beforeEach } from "vitest";
import type { Session } from "@supabase/supabase-js";
import {
  getCurrentSession,
  resetAuthSession,
  subscribeToSession,
} from "@/lib/auth-session";

const { getSession, onAuthStateChange } = vi.hoisted(() => ({
  getSession: vi.fn(),
  onAuthStateChange: vi.fn(),
}));

vi.mock("@/lib/supabase", () => ({
  createClient: () => ({ auth: { getSession, onAuthStateChange } }),
}));

const inAnHour = () => Math.floor(Date.now() / 1000) + 3600;
const session = (token: string, expiresAt = inAnHour()) =>
  ({ access_token: token, expires_at: expiresAt, user: { id: "u1" } }) as Session;

/** The callback the module registered with onAuthStateChange. */
const authCallback = () =>
  onAuthStateChange.mock.calls[0][0] as (event: string, s: Session | null) => void;

describe("auth-session", () => {
  beforeEach(() => {
    getSession.mockReset();
    onAuthStateChange.mockReset();
    resetAuthSession();
  });

  it("asks Supabase once when many callers ask at the same time", async () => {
    getSession.mockResolvedValue({ data: { session: session("tok") } });

    const results = await Promise.all(
      Array.from({ length: 20 }, () => getCurrentSession()),
    );

    expect(getSession).toHaveBeenCalledTimes(1);
    expect(results.every((s) => s?.access_token === "tok")).toBe(true);
  });

  it("answers later reads from memory without touching Supabase", async () => {
    getSession.mockResolvedValue({ data: { session: session("tok") } });
    await getCurrentSession();

    await getCurrentSession();
    await getCurrentSession();

    expect(getSession).toHaveBeenCalledTimes(1);
  });

  it("remembers a signed-out visitor too", async () => {
    getSession.mockResolvedValue({ data: { session: null } });

    expect(await getCurrentSession()).toBeNull();
    expect(await getCurrentSession()).toBeNull();
    expect(getSession).toHaveBeenCalledTimes(1);
  });

  it("subscribes to auth changes once", async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    await getCurrentSession();
    subscribeToSession(() => {});
    await getCurrentSession();

    expect(onAuthStateChange).toHaveBeenCalledTimes(1);
  });

  it("picks up sign-in, token refresh and sign-out", async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    await getCurrentSession();

    authCallback()("SIGNED_IN", session("fresh"));
    expect((await getCurrentSession())?.access_token).toBe("fresh");

    authCallback()("TOKEN_REFRESHED", session("refreshed"));
    expect((await getCurrentSession())?.access_token).toBe("refreshed");

    authCallback()("SIGNED_OUT", null);
    expect(await getCurrentSession()).toBeNull();
    expect(getSession).toHaveBeenCalledTimes(1);
  });

  it("asks Supabase again when the cached token is about to expire", async () => {
    const soon = Math.floor(Date.now() / 1000) + 5;
    getSession
      .mockResolvedValueOnce({ data: { session: session("old", soon) } })
      .mockResolvedValueOnce({ data: { session: session("renewed") } });

    expect((await getCurrentSession())?.access_token).toBe("old");
    expect((await getCurrentSession())?.access_token).toBe("renewed");
    expect(getSession).toHaveBeenCalledTimes(2);
  });

  it("returns null when Supabase fails, and tries again next time", async () => {
    getSession
      .mockRejectedValueOnce(new Error("storage unavailable"))
      .mockResolvedValueOnce({ data: { session: session("tok") } });

    expect(await getCurrentSession()).toBeNull();
    expect((await getCurrentSession())?.access_token).toBe("tok");
  });

  it("tells subscribers about changes until they unsubscribe", async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    const listener = vi.fn();
    const unsubscribe = subscribeToSession(listener);

    authCallback()("SIGNED_IN", session("a"));
    expect(listener).toHaveBeenCalledTimes(1);

    unsubscribe();
    authCallback()("SIGNED_OUT", null);
    expect(listener).toHaveBeenCalledTimes(1);
  });
});
