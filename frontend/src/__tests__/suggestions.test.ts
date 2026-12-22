import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", () => ({ apiFetch }));

import { CircleHelp, Clock, GitCompare, Lightbulb, TrendingUp } from "lucide-react";
import {
  MOCK_SUGGESTIONS,
  dismissSuggestion,
  executeSuggestionPath,
  fetchSuggestions,
  refreshSuggestions,
  suggestionHref,
  suggestionType,
} from "@/lib/suggestions";
import { getNotificationHref } from "@/components/shared/NotificationBell";
import type { Notification } from "@/types/notification";

afterEach(() => {
  apiFetch.mockReset();
  vi.unstubAllEnvs();
});

describe("suggestions", () => {
  it("has the icon for each kind, and a fallback", () => {
    expect(suggestionType("knowledge_gap")).toEqual({ label: "Knowledge gap", icon: CircleHelp });
    expect(suggestionType("stale_knowledge").icon).toBe(Clock);
    expect(suggestionType("incomplete_comparison").icon).toBe(GitCompare);
    expect(suggestionType("trending").icon).toBe(TrendingUp);
    expect(suggestionType("something_new")).toEqual({ label: "Suggestion", icon: Lightbulb });
  });

  it("links Research now to the home page with the id and question", () => {
    const href = suggestionHref({ id: "a b", suggested_query: "kafka vs rabbitmq: when & why?" });
    const url = new URL(href, "http://x");
    expect(url.pathname).toBe("/");
    expect(url.searchParams.get("suggestion")).toBe("a b");
    expect(url.searchParams.get("q")).toBe("kafka vs rabbitmq: when & why?");
    expect(executeSuggestionPath("a/b")).toBe("/api/v1/suggestions/a%2Fb/execute");
  });

  it("calls the backend, never sample data, outside mock mode", async () => {
    apiFetch.mockResolvedValueOnce([MOCK_SUGGESTIONS[0]]);
    expect(await fetchSuggestions()).toEqual([MOCK_SUGGESTIONS[0]]);
    expect(apiFetch).toHaveBeenLastCalledWith("/api/v1/suggestions");

    apiFetch.mockResolvedValueOnce(null);
    expect(await refreshSuggestions()).toEqual([]);
    expect(apiFetch).toHaveBeenLastCalledWith("/api/v1/suggestions/refresh", { method: "POST" });

    apiFetch.mockResolvedValueOnce(undefined);
    await dismissSuggestion("s/1");
    expect(apiFetch).toHaveBeenLastCalledWith("/api/v1/suggestions/s%2F1/dismiss", {
      method: "POST",
    });

    apiFetch.mockRejectedValueOnce(new Error("500"));
    await expect(fetchSuggestions()).rejects.toThrow("500");
  });

  it("uses sample suggestions only in mock mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
    const list = await fetchSuggestions();
    expect(new Set(list.map((s) => s.type))).toEqual(
      new Set(["knowledge_gap", "stale_knowledge", "incomplete_comparison", "trending"]),
    );
    await dismissSuggestion(list[0].id);
    expect(apiFetch).not.toHaveBeenCalled();
  });
});

describe("notification links", () => {
  const base: Notification = {
    id: "n1",
    type: "proactive_research",
    title: "t",
    body: "b",
    is_read: false,
    created_at: "2026-12-21T09:00:00Z",
  };

  it("a new suggestion goes straight to research", () => {
    const href = getNotificationHref({
      ...base,
      suggestion_id: "s1",
      suggestion_query: "Explore raft?",
    });
    expect(href).toBe("/?suggestion=s1&q=Explore+raft%3F");
  });

  it("finished research opens its session; a summary opens the list", () => {
    expect(getNotificationHref({ ...base, session_id: "abc" })).toBe("/session/abc");
    expect(getNotificationHref(base)).toBe("/dashboard#suggestions");
    expect(getNotificationHref({ ...base, type: "knowledge_update" })).toBe("/dashboard");
  });
});
