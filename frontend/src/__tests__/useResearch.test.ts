import { renderHook, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { CONNECTION_LOST_MESSAGE, useResearch } from "@/hooks/useResearch";

vi.mock("@/lib/mock-sse", () => ({
  shouldUseMock: () => false,
  createMockResponse: vi.fn(),
}));

// `open` leaves the stream running, for checks made mid-run.
function createSSEStream(
  events: Array<{ event: string; data: string }>,
  { open = false } = {},
) {
  const encoder = new TextEncoder();
  const chunks = events
    .map((e) => `event: ${e.event}\ndata: ${e.data}\n\n`)
    .join("");

  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(chunks));
      if (!open) controller.close();
    },
  });
}

describe("useResearch", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    globalThis.fetch = originalFetch;
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  it("starts in idle phase with empty state", () => {
    const { result } = renderHook(() => useResearch());

    expect(result.current.phase).toBe("idle");
    expect(result.current.tokens).toBe("");
    expect(result.current.citations).toEqual([]);
    expect(result.current.sourceStatuses).toEqual([]);
    expect(result.current.sessionId).toBeNull();
    expect(result.current.error).toBeNull();
    expect(result.current.isStreaming).toBe(false);
  });

  it("transitions through phases during research", async () => {
    const sseEvents = [
      {
        event: "status",
        data: JSON.stringify({ phase: "decomposing", message: "Analyzing..." }),
      },
      {
        event: "status",
        data: JSON.stringify({ phase: "searching", message: "Searching...", sources_active: 2 }),
      },
      {
        event: "source_complete",
        data: JSON.stringify({
          source: "duckduckgo",
          results_count: 5,
          latency_ms: 200,
        }),
      },
      {
        event: "status",
        data: JSON.stringify({ phase: "synthesizing", message: "Generating..." }),
      },
      {
        event: "token",
        data: JSON.stringify({ content: "Hello " }),
      },
      {
        event: "token",
        data: JSON.stringify({ content: "world" }),
      },
      {
        event: "complete",
        data: JSON.stringify({
          session_id: "test-session-123",
          sources_used: 2,
          latency_ms: 1500,
          citations: [
            {
              id: 1,
              title: "Test Citation",
              url: "https://example.com",
              source_name: "duckduckgo",
              relevance_score: 0.9,
            },
          ],
        }),
      },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(sseEvents), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch(
        "test query",
        ["duckduckgo", "reddit"],
        "standard",
      );
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(result.current.phase).toBe("complete");
    expect(result.current.tokens).toBe("Hello world");
    expect(result.current.citations).toHaveLength(1);
    expect(result.current.citations[0].title).toBe("Test Citation");
    expect(result.current.sessionId).toBe("test-session-123");
  });

  it("accumulates tokens from token events", async () => {
    const sseEvents = [
      { event: "token", data: JSON.stringify({ content: "Part1 " }) },
      { event: "token", data: JSON.stringify({ content: "Part2 " }) },
      { event: "token", data: JSON.stringify({ content: "Part3" }) },
      {
        event: "complete",
        data: JSON.stringify({
          session_id: "s1",
          sources_used: 1,
          latency_ms: 500,
          citations: [],
        }),
      },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(sseEvents), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch("test", ["duckduckgo"], "quick");
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(result.current.tokens).toBe("Part1 Part2 Part3");
  });

  it("populates citations on complete event", async () => {
    const citations = [
      {
        id: 1,
        title: "Citation A",
        url: "https://a.com",
        source_name: "duckduckgo",
        relevance_score: 0.9,
      },
      { id: 2, title: "Citation B", url: "https://b.com", source_name: "reddit", relevance_score: 0.8 },
    ];

    const sseEvents = [
      {
        event: "complete",
        data: JSON.stringify({
          session_id: "s2",
          sources_used: 2,
          latency_ms: 800,
          citations,
        }),
      },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(sseEvents), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch("test", ["duckduckgo", "reddit"], "standard");
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(result.current.citations).toHaveLength(2);
    expect(result.current.citations[0].title).toBe("Citation A");
    expect(result.current.citations[1].title).toBe("Citation B");
  });

  it("handles error events", async () => {
    const sseEvents = [
      {
        event: "error",
        data: JSON.stringify({ message: "Rate limit exceeded", code: "RATE_LIMIT" }),
      },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(sseEvents), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch("test", ["duckduckgo"], "quick");
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(result.current.phase).toBe("error");
    expect(result.current.error).toBe("Rate limit exceeded");
  });

  it("resets state correctly", async () => {
    const sseEvents = [
      { event: "token", data: JSON.stringify({ content: "data" }) },
      {
        event: "complete",
        data: JSON.stringify({
          session_id: "s3",
          sources_used: 1,
          latency_ms: 100,
          citations: [
            {
              id: 1,
              title: "C",
              url: "https://c.com",
              source_name: "duckduckgo",
              relevance_score: 0.5,
            },
          ],
        }),
      },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(sseEvents), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch("test", ["duckduckgo"], "quick");
      await vi.advanceTimersByTimeAsync(200);
    });

    expect(result.current.phase).toBe("complete");

    act(() => {
      result.current.reset();
    });

    expect(result.current.phase).toBe("idle");
    expect(result.current.tokens).toBe("");
    expect(result.current.citations).toEqual([]);
    expect(result.current.sessionId).toBeNull();
    expect(result.current.error).toBeNull();
  });

  it("builds initial source statuses on startResearch", async () => {
    globalThis.fetch = vi.fn().mockReturnValue(new Promise(() => {}));

    const { result } = renderHook(() => useResearch());

    await act(async () => {
      result.current.startResearch("test", ["duckduckgo", "reddit"], "standard");
      await vi.advanceTimersByTimeAsync(50);
    });

    expect(result.current.sourceStatuses).toHaveLength(2);
    expect(result.current.sourceStatuses[0].name).toBe("duckduckgo");
    expect(result.current.sourceStatuses[0].status).toBe("waiting");
    expect(result.current.sourceStatuses[1].name).toBe("reddit");
    expect(result.current.sourceStatuses[1].status).toBe("waiting");
  });
});

describe("useResearch source pills settle when the stream ends", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  async function run(events: Array<{ event: string; data: string }>) {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(events), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startResearch("q", ["duckduckgo", "reddit"], "standard");
      await vi.advanceTimersByTimeAsync(200);
    });
    return result;
  }

  const complete = {
    event: "complete",
    data: JSON.stringify({ session_id: "s1", sources_used: 3, citations: [] }),
  };

  it("marks every source as cached when the answer comes from cache", async () => {
    const result = await run([
      {
        event: "status",
        data: JSON.stringify({ phase: "cached", session_id: "s1" }),
      },
      { event: "token", data: JSON.stringify({ content: "Cached answer" }) },
      complete,
    ]);
    expect(result.current.phase).toBe("complete");
    expect(result.current.sourceStatuses.map((s) => s.status)).toEqual([
      "cached",
      "cached",
    ]);
  });

  it("marks sources that never reported as skipped on complete", async () => {
    const result = await run([
      { event: "status", data: JSON.stringify({ phase: "searching" }) },
      {
        event: "source_complete",
        data: JSON.stringify({
          source: "duckduckgo",
          results_count: 4,
          latency_ms: 90,
        }),
      },
      complete,
    ]);
    const byName = Object.fromEntries(
      result.current.sourceStatuses.map((s) => [s.name, s.status]),
    );
    expect(byName).toEqual({ duckduckgo: "done", reddit: "skipped" });
  });

  it("stops the spinners when the stream ends in an error", async () => {
    const result = await run([
      { event: "status", data: JSON.stringify({ phase: "searching" }) },
      { event: "error", data: JSON.stringify({ message: "Research failed" }) },
    ]);
    expect(result.current.phase).toBe("error");
    expect(
      result.current.sourceStatuses.every((s) => s.status === "skipped"),
    ).toBe(true);
  });

  it("reports a stream that closes before the answer finished", async () => {
    const result = await run([
      { event: "status", data: JSON.stringify({ phase: "synthesizing" }) },
      { event: "token", data: JSON.stringify({ content: "Half an " }) },
    ]);
    expect(result.current.phase).toBe("error");
    expect(result.current.error).toBe(CONNECTION_LOST_MESSAGE);
    expect(result.current.isStreaming).toBe(false);
    expect(
      result.current.sourceStatuses.every((s) => s.status === "skipped"),
    ).toBe(true);
  });

  it("keeps the backend's explanation from an error event", async () => {
    const message =
      "The AI model is over its usage limit right now. Please try again in a minute.";
    const result = await run([
      { event: "status", data: JSON.stringify({ phase: "synthesizing" }) },
      {
        event: "error",
        data: JSON.stringify({ message, code: "model_rate_limited" }),
      },
    ]);
    expect(result.current.phase).toBe("error");
    expect(result.current.error).toBe(message);
  });

  it("does not turn a finished answer into an error when the stream closes", async () => {
    const result = await run([
      { event: "token", data: JSON.stringify({ content: "Done." }) },
      complete,
    ]);
    expect(result.current.phase).toBe("complete");
    expect(result.current.error).toBeNull();
  });
});

describe("settlePendingSources", () => {
  it("returns the same array when nothing is pending", async () => {
    const { settlePendingSources } = await import("@/hooks/useResearch");
    const statuses = [
      { name: "a", displayName: "A", status: "done" as const, resultsCount: 1 },
      { name: "b", displayName: "B", status: "error" as const, error: "x" },
    ];
    expect(settlePendingSources(statuses, "skipped")).toBe(statuses);
  });
});

describe("useResearch: Deep research (the agent)", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  const sse = (event: string, data: unknown) => ({ event, data: JSON.stringify(data) });

  async function deepRun(
    events: Array<{ event: string; data: string }>,
    { open = false } = {},
  ) {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(events, { open }), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startResearch("q", ["wikipedia", "arxiv", "reddit"], "deep");
      await vi.advanceTimersByTimeAsync(200);
    });
    return result;
  }

  it("starts in the planning phase", async () => {
    globalThis.fetch = vi.fn().mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startResearch("q", ["wikipedia"], "deep");
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(result.current.phase).toBe("planning");
  });

  it("collects typed, timestamped agent events and the run summary", async () => {
    const result = await deepRun([
      sse("status", { phase: "planning", session_id: "s1" }),
      sse("agent_thinking", { agent: "coordinator", iteration: 1, reasoning: "Search first." }),
      sse("agent_action", { agent: "coordinator", iteration: 1, action: "search", sources: ["arxiv"] }),
      sse("agent_action_complete", { agent: "coordinator", iteration: 1, action: "search", results_count: 4, duration_ms: 900 }),
      sse("agent_evaluation", { agent: "coordinator", iteration: 1, confidence: 0.8, gaps: [], decision: "synthesize" }),
      sse("agent_thinking", "not an object"),
      sse("complete", {
        session_id: "s1",
        sources_used: 4,
        citations: [],
        agent: { iterations: 1, confidence: 0.8, insufficient: false, tools_used: ["search"], stop_reason: "confident enough" },
      }),
    ]);
    const events = result.current.agentEvents;
    expect(events.map((e) => e.type)).toEqual(["thinking", "action", "action_complete", "evaluation"]);
    expect(events.every((e) => typeof e.at === "number" && e.at > 0)).toBe(true);
    expect(result.current.agentSummary).toEqual({
      iterations: 1,
      confidence: 0.8,
      insufficient: false,
      tools_used: ["search"],
      stop_reason: "confident enough",
    });
  });

  it("keeps the saved answer's turn id for its agent trace", async () => {
    const result = await deepRun([
      sse("status", { phase: "planning", session_id: "s1" }),
      sse("complete", {
        session_id: "s1",
        turn_id: "turn-9",
        sources_used: 0,
        citations: [],
        agent: { iterations: 1, confidence: 0.8, insufficient: false, tools_used: [], stop_reason: "", mode: "multi", agents: ["academic"] },
      }),
    ]);
    expect(result.current.turnId).toBe("turn-9");
    expect(result.current.agentSummary?.mode).toBe("multi");
    act(() => result.current.reset());
    expect(result.current.turnId).toBeNull();
  });

  it("has no turn id when nothing was saved", async () => {
    const result = await deepRun([
      sse("complete", { session_id: "s1", sources_used: 0, citations: [] }),
    ]);
    expect(result.current.turnId).toBeNull();
  });

  it("only marks the sources a step searches as searching", async () => {
    const result = await deepRun([
      sse("status", { phase: "planning", session_id: "s1" }),
      sse("agent_action", { agent: "coordinator", iteration: 1, action: "search", sources: ["arxiv", "Wikipedia"] }),
      sse("status", { phase: "searching", sources_active: 3 }),
    ], { open: true });
    const byName = Object.fromEntries(result.current.sourceStatuses.map((s) => [s.name, s.status]));
    expect(byName).toEqual({ wikipedia: "searching", arxiv: "searching", reddit: "waiting" });
  });

  it("sends the depth with a follow-up", async () => {
    const fetchMock = vi.fn().mockReturnValue(new Promise(() => {}));
    globalThis.fetch = fetchMock;
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startFollowUp("s1", "and vacuum?", "deep");
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(result.current.phase).toBe("planning");
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/research/s1/followup");
    expect(JSON.parse(init.body)).toEqual({ query: "and vacuum?", depth: "deep" });

    await act(async () => {
      result.current.startFollowUp("s1", "and indexes?");
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ query: "and indexes?" });
  });
});

describe("useResearch: running a suggestion", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  it("streams the suggestion's execute endpoint with the sources and depth", async () => {
    const fetchMock = vi.fn().mockReturnValue(new Promise(() => {}));
    globalThis.fetch = fetchMock;
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startSuggestion("sug 1", ["wikipedia", "arxiv"], "quick");
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(result.current.phase).toBe("decomposing");
    expect(result.current.sourceStatuses.map((s) => s.name)).toEqual(["wikipedia", "arxiv"]);
    const [url, init] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/v1/suggestions/sug%201/execute");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ sources: ["wikipedia", "arxiv"], depth: "quick" });
  });

  it("starts Deep suggestions in the planning phase", async () => {
    globalThis.fetch = vi.fn().mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useResearch());
    await act(async () => {
      result.current.startSuggestion("s", ["wikipedia"], "deep");
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(result.current.phase).toBe("planning");
  });
});
