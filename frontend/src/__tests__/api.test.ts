import { describe, it, expect, vi, afterEach } from "vitest";
import { apiFetch, getAuthHeaders } from "@/lib/api";
import { resetAuthSession } from "@/lib/auth-session";

const { getSession } = vi.hoisted(() => ({ getSession: vi.fn() }));

vi.mock("@/lib/supabase", () => ({
  createClient: () => ({ auth: { getSession, onAuthStateChange: vi.fn() } }),
}));

describe("api", () => {
  const originalFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = originalFetch;
    getSession.mockReset();
    resetAuthSession();
  });

  it("builds a bearer header from the Supabase session", async () => {
    getSession.mockResolvedValue({
      data: { session: { access_token: "tok-123" } },
    });

    await expect(getAuthHeaders()).resolves.toEqual({
      Authorization: "Bearer tok-123",
    });
  });

  it("returns no auth header when signed out", async () => {
    getSession.mockResolvedValue({ data: { session: null } });

    await expect(getAuthHeaders()).resolves.toEqual({});
  });

  it("returns no auth header when the session lookup fails", async () => {
    getSession.mockRejectedValue(new Error("storage unavailable"));

    await expect(getAuthHeaders()).resolves.toEqual({});
  });

  it("sends the token and accepts an empty 204 reply", async () => {
    getSession.mockResolvedValue({
      data: { session: { access_token: "tok-123" } },
    });
    const fetchMock = vi
      .fn()
      .mockResolvedValue(new Response(null, { status: 204 }));
    globalThis.fetch = fetchMock;

    await expect(
      apiFetch("/api/v1/sessions/abc", { method: "DELETE" }),
    ).resolves.toBeUndefined();
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      Authorization: "Bearer tok-123",
    });
  });
});
