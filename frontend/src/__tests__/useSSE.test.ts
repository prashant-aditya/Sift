import { renderHook, act } from "@testing-library/react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { useSSE } from "@/hooks/useSSE";

vi.mock("@/lib/mock-sse", () => ({
  shouldUseMock: () => false,
  createMockResponse: vi.fn(),
}));

const { getAuthHeaders } = vi.hoisted(() => ({
  getAuthHeaders: vi.fn().mockResolvedValue({}),
}));

vi.mock("@/lib/api", () => ({ getAuthHeaders }));

function createSSEStream(events: Array<{ event: string; data: string }>) {
  const encoder = new TextEncoder();
  const chunks = events
    .map((e) => `event: ${e.event}\ndata: ${e.data}\n\n`)
    .join("");

  return new ReadableStream<Uint8Array>({
    start(controller) {
      controller.enqueue(encoder.encode(chunks));
      controller.close();
    },
  });
}

describe("useSSE", () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    globalThis.fetch = originalFetch;
  });

  it("parses SSE event format correctly", async () => {
    const events = [
      { event: "status", data: JSON.stringify({ phase: "searching" }) },
      { event: "token", data: JSON.stringify({ content: "Hello" }) },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(events), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const receivedEvents: Array<{ event: string; data: string }> = [];
    const onEvent = vi.fn((e: { event: string; data: string }) =>
      receivedEvents.push(e),
    );

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent,
      }),
    );

    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(onEvent).toHaveBeenCalledTimes(2);
    expect(receivedEvents[0]).toEqual({
      event: "status",
      data: JSON.stringify({ phase: "searching" }),
    });
    expect(receivedEvents[1]).toEqual({
      event: "token",
      data: JSON.stringify({ content: "Hello" }),
    });
  });

  it("sends the signed-in user's bearer token", async () => {
    getAuthHeaders.mockResolvedValueOnce({ Authorization: "Bearer tok-123" });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(createSSEStream([]), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    globalThis.fetch = fetchMock;

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent: vi.fn(),
      }),
    );

    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][1].headers).toMatchObject({
      Accept: "text/event-stream",
      Authorization: "Bearer tok-123",
    });
  });

  it("handles abort correctly", async () => {
    const neverResolve = new Promise<Response>(() => {});
    globalThis.fetch = vi.fn().mockReturnValue(neverResolve);

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent: vi.fn(),
      }),
    );

    await act(async () => {
      result.current.start();
    });

    await act(async () => {
      result.current.abort();
    });

    expect(result.current.isConnected).toBe(false);
  });

  it("handles connection error and retries up to maxRetries", async () => {
    globalThis.fetch = vi
      .fn()
      .mockRejectedValue(new Error("Network failure"));

    const onClose = vi.fn();

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent: vi.fn(),
        onClose,
        maxRetries: 0,
      }),
    );

    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(500);
    });

    expect(result.current.error).toBeInstanceOf(Error);
    expect(result.current.error?.message).toBe("Network failure");
    expect(result.current.isConnected).toBe(false);
  });

  it("calls onOpen when connection is established", async () => {
    const events = [
      { event: "status", data: JSON.stringify({ phase: "searching" }) },
    ];

    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(createSSEStream(events), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const onOpen = vi.fn();

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent: vi.fn(),
        onOpen,
      }),
    );

    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(100);
    });

    expect(onOpen).toHaveBeenCalledTimes(1);
  });

  it("reports error for non-200 responses", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(null, { status: 500, statusText: "Internal Server Error" }),
    );

    const onClose = vi.fn();

    const { result } = renderHook(() =>
      useSSE({
        url: "http://localhost:8000/api/v1/research",
        onEvent: vi.fn(),
        onClose,
        maxRetries: 0,
      }),
    );

    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(500);
    });

    expect(result.current.error).toBeInstanceOf(Error);
    expect(result.current.error?.message).toContain("500");
  });

  it("does not resend the request when the stream breaks after opening", async () => {
    // The server is already running the research; a resend would start a
    // second run, so a dropped stream is reported instead.
    const encoder = new TextEncoder();
    let reads = 0;
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        reads += 1;
        if (reads === 1) {
          controller.enqueue(
            encoder.encode('event: status\ndata: {"phase":"searching"}\n\n'),
          );
        } else {
          controller.error(new Error("network changed"));
        }
      },
    });
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    );
    const onEvent = vi.fn();
    const onClose = vi.fn();

    const { result } = renderHook(() =>
      useSSE({ url: "http://localhost:8000/api/v1/research", onEvent, onClose, maxRetries: 3 }),
    );
    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(20_000);
    });

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(onEvent).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(result.current.error?.message).toBe("network changed");
  });

  it("does not retry a 4xx response", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(null, { status: 401, statusText: "Unauthorized" }),
    );
    const onClose = vi.fn();

    const { result } = renderHook(() =>
      useSSE({ url: "http://localhost:8000/api/v1/research", onEvent: vi.fn(), onClose, maxRetries: 3 }),
    );
    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(20_000);
    });

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(result.current.error?.message).toContain("401");
  });

  it("retries a connection that fails before opening", async () => {
    const events = [{ event: "status", data: JSON.stringify({ phase: "searching" }) }];
    globalThis.fetch = vi
      .fn()
      .mockRejectedValueOnce(new Error("Network failure"))
      .mockResolvedValueOnce(
        new Response(createSSEStream(events), {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        }),
      );
    const onEvent = vi.fn();

    const { result } = renderHook(() =>
      useSSE({ url: "http://localhost:8000/api/v1/research", onEvent, maxRetries: 1 }),
    );
    await act(async () => {
      result.current.start();
      await vi.advanceTimersByTimeAsync(5_000);
    });

    expect(globalThis.fetch).toHaveBeenCalledTimes(2);
    expect(onEvent).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBeNull();
  });
});
