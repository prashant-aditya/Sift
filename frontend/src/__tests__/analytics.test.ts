import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiFetch }));

import { fetchAnalytics, isEmptyAnalytics } from "@/lib/analytics";
import { getMockAnalytics } from "@/lib/mock-analytics";

afterEach(() => {
  apiFetch.mockReset();
  vi.unstubAllEnvs();
});

describe("analytics", () => {
  it("loads real analytics and never falls back to sample numbers", async () => {
    apiFetch.mockRejectedValue(new Error("500"));
    await expect(fetchAnalytics()).rejects.toThrow("500");
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/analytics");
  });

  it("uses sample numbers only in mock mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
    const data = await fetchAnalytics();
    expect(data.total_queries).toBeGreaterThan(0);
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("recognises an account with no research yet", () => {
    const sample = getMockAnalytics();
    expect(isEmptyAnalytics(sample)).toBe(false);
    expect(isEmptyAnalytics({ ...sample, total_queries: 0, total_sessions: 0 })).toBe(true);
  });
});
