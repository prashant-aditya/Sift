/**
 * Day 28 benchmark: how long a streamed token takes to reach the page.
 * Target: under 50 ms from the SSE event arriving to the text being in the DOM.
 * Measures the real path: fetch stream → SSE parser → useResearch → the
 * answer component (Markdown, citation markers) → DOM, with React scheduling
 * as in a browser (no act()), at the end of a long answer: every token
 * re-renders the whole answer, so that is the slowest case.
 */
import { useEffect } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useResearch } from "@/hooks/useResearch";
import { ResearchStream } from "@/components/research/ResearchStream";
import { TooltipProvider } from "@/components/ui/tooltip";

vi.mock("@/lib/mock-sse", () => ({
  shouldUseMock: () => false,
  createMockResponse: vi.fn(),
}));

const TOKENS = 40;
const TARGET_MS = 50;

// About 2,000 characters of Markdown, as a long answer has before its end.
const LONG_ANSWER = Array.from(
  { length: 12 },
  (_, i) =>
    `## Part ${i + 1}\n\nPostgreSQL keeps old row versions so readers never block writers [1]. ` +
    `Vacuum reclaims the space later [2].\n\n- Snapshot isolation [3]\n- Write amplification [1]\n`,
).join("\n");

type Start = ReturnType<typeof useResearch>["startResearch"];

function Answer({ onReady }: { onReady: (start: Start) => void }) {
  const research = useResearch();
  const { startResearch } = research;
  useEffect(() => {
    onReady(startResearch);
  }, [onReady, startResearch]);
  return (
    <TooltipProvider>
      <div data-testid="answer">
        <ResearchStream tokens={research.tokens} citations={[]} isStreaming={research.isStreaming} />
      </div>
    </TooltipProvider>
  );
}

describe("token rendering lag", () => {
  const originalFetch = globalThis.fetch;
  const g = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const actEnvironment = g.IS_REACT_ACT_ENVIRONMENT;

  beforeEach(() => {
    // Let React schedule renders itself, as it does in a browser.
    g.IS_REACT_ACT_ENVIRONMENT = false;
  });

  afterEach(() => {
    g.IS_REACT_ACT_ENVIRONMENT = actEnvironment;
    globalThis.fetch = originalFetch;
  });

  it(`shows each token within ${TARGET_MS} ms of its event`, async () => {
    const encoder = new TextEncoder();
    let controller!: ReadableStreamDefaultController<Uint8Array>;
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        controller = c;
      },
    });
    globalThis.fetch = vi.fn().mockResolvedValue(
      new Response(stream, { status: 200, headers: { "Content-Type": "text/event-stream" } }),
    );

    const ready: { start: Start | null } = { start: null };
    render(
      <Answer
        onReady={(fn) => {
          ready.start = fn;
        }}
      />,
    );
    await waitFor(() => expect(ready.start).not.toBeNull());
    ready.start!("token lag", [], "standard");
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled());
    const answer = screen.getByTestId("answer");
    controller.enqueue(
      encoder.encode(`event: token\ndata: ${JSON.stringify({ content: LONG_ANSWER })}\n\n`),
    );
    // The answer is on screen, rendered as Markdown (headings exist).
    await waitFor(() => expect(answer.querySelectorAll("h2").length).toBe(12));

    const lags: number[] = [];
    for (let i = 0; i < TOKENS; i++) {
      const word = `<${i}> `;
      const shown = new Promise<number>((resolve) => {
        const observer = new MutationObserver(() => {
          if (answer.textContent?.includes(`<${i}>`)) {
            observer.disconnect();
            resolve(performance.now());
          }
        });
        observer.observe(answer, { childList: true, subtree: true, characterData: true });
      });
      const sent = performance.now();
      controller.enqueue(
        encoder.encode(`event: token\ndata: ${JSON.stringify({ content: word })}\n\n`),
      );
      lags.push((await shown) - sent);
    }
    controller.close();

    const sorted = [...lags].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    const p95 = sorted[Math.floor(sorted.length * 0.95)];
    console.info(
      `token lag over ${TOKENS} tokens after ${LONG_ANSWER.length} characters: median ${median.toFixed(1)} ms, p95 ${p95.toFixed(1)} ms, max ${sorted.at(-1)!.toFixed(1)} ms`,
    );
    expect(median).toBeLessThan(TARGET_MS);
    expect(p95).toBeLessThan(TARGET_MS);
  });
});
