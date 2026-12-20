import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { apiFetch, auth, toast } = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  auth: { isAuthenticated: false, isLoading: false },
  toast: { success: vi.fn(), error: vi.fn() },
}));

vi.mock("@/lib/api", () => ({
  apiFetch,
  apiErrorMessage: (_e: unknown, fallback = "Something went wrong.") => fallback,
}));
vi.mock("@/hooks/useAuth", () => ({ useAuth: () => auth }));
vi.mock("sonner", () => ({ toast }));

import { useSession } from "@/hooks/useSession";
import { notifySessionsChanged } from "@/lib/sessions";

const row = (id: string, name: string) => ({
  id,
  name,
  status: "active",
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-01T10:00:00Z",
});

beforeEach(() => {
  auth.isAuthenticated = false;
  auth.isLoading = false;
});

afterEach(() => {
  apiFetch.mockReset();
  toast.success.mockReset();
  toast.error.mockReset();
  vi.unstubAllEnvs();
});

describe("useSession", () => {
  it("makes no request and shows no sessions when signed out", async () => {
    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.sessions).toEqual([]);
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("shows sample sessions only in mock mode", () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
    const { result } = renderHook(() => useSession());
    expect(result.current.sessions.length).toBeGreaterThan(0);
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("loads the signed-in user's sessions", async () => {
    auth.isAuthenticated = true;
    apiFetch.mockResolvedValue({ data: [row("a", "Raft vs Paxos")], meta: {} });

    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));
    expect(result.current.sessions[0].title).toBe("Raft vs Paxos");
    expect(apiFetch).toHaveBeenCalledWith(
      "/api/v1/sessions?include_shared=true&per_page=100&page=1",
    );
    // A short first page means there is nothing more to load.
    expect(apiFetch).toHaveBeenCalledTimes(1);
  });

  it("loads every page, not just the newest 20 sessions", async () => {
    auth.isAuthenticated = true;
    const full = Array.from({ length: 100 }, (_, i) => row(`p1-${i}`, `Session ${i}`));
    apiFetch
      .mockResolvedValueOnce({ data: full, meta: {} })
      .mockResolvedValueOnce({ data: [row("p2-0", "Oldest session")], meta: {} });

    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.sessions).toHaveLength(101));
    expect(result.current.sessions.at(-1)?.title).toBe("Oldest session");
    expect(apiFetch).toHaveBeenLastCalledWith(
      "/api/v1/sessions?include_shared=true&per_page=100&page=2",
    );
  });

  it("reports a load failure instead of showing sample data", async () => {
    auth.isAuthenticated = true;
    apiFetch.mockRejectedValue(new Error("500"));

    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.error).toBe("Couldn't load your sessions."));
    expect(result.current.sessions).toEqual([]);
  });

  it("reloads when a research run finishes", async () => {
    auth.isAuthenticated = true;
    apiFetch.mockResolvedValueOnce({ data: [], meta: {} });
    apiFetch.mockResolvedValueOnce({ data: [row("b", "New one")], meta: {} });

    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(1));
    act(() => notifySessionsChanged());
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));
  });

  it("puts an archived session back and says so when archiving fails", async () => {
    auth.isAuthenticated = true;
    apiFetch.mockResolvedValueOnce({ data: [row("a", "Keep me")], meta: {} });
    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));

    apiFetch.mockRejectedValueOnce(new Error("403"));
    await act(() => result.current.archiveSession("a"));

    expect(result.current.sessions).toHaveLength(1);
    expect(toast.error).toHaveBeenCalledWith("Couldn't archive the session", expect.anything());
  });

  it("renames optimistically and confirms", async () => {
    auth.isAuthenticated = true;
    apiFetch.mockResolvedValueOnce({ data: [row("a", "Old")], meta: {} });
    const { result } = renderHook(() => useSession());
    await waitFor(() => expect(result.current.sessions).toHaveLength(1));

    apiFetch.mockResolvedValueOnce({});
    await act(() => result.current.renameSession("a", "New"));

    expect(result.current.sessions[0].title).toBe("New");
    expect(apiFetch).toHaveBeenLastCalledWith("/api/v1/sessions/a", {
      method: "PATCH",
      body: JSON.stringify({ name: "New" }),
    });
    expect(toast.success).toHaveBeenCalledWith("Session renamed");
  });
});
