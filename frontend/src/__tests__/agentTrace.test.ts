import { afterEach, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch,
}));

import { ApiError } from "@/lib/api";
import {
  buildTraceFromEvents,
  fetchAgentTrace,
  mockAgentTrace,
  findCitationTarget,
  traceStepCount,
} from "@/lib/agent-trace";
import { describeRunSummary, listAgents, agentActionLabel } from "@/lib/agents";
import { MOCK_MULTI_AGENT_RUN, isComparisonQuestion } from "@/lib/mock-agent-runs";
import { MOCK_CITATIONS } from "@/lib/mock-sse";
import { parseAgentEvent } from "@/hooks/useResearch";
import type { AgentEvent } from "@/types/agent";

function teamEvents(): AgentEvent[] {
  return MOCK_MULTI_AGENT_RUN.map((s, i) => parseAgentEvent(s.event, JSON.stringify(s.data), 1000 + i)).filter(
    (e): e is AgentEvent => e !== null,
  );
}

function ev(type: string, data: Record<string, unknown>): AgentEvent {
  return parseAgentEvent(`agent_${type}`, JSON.stringify({ agent: "coordinator", ...data }), 0)!;
}

afterEach(() => {
  apiFetch.mockReset();
  vi.unstubAllEnvs();
});

describe("buildTraceFromEvents", () => {
  it("is null without agent events", () => {
    expect(buildTraceFromEvents([])).toBeNull();
  });

  it("rebuilds a team run: who was sent and why, then each agent's steps", () => {
    const trace = buildTraceFromEvents(teamEvents(), {
      sessionId: "s1",
      turnId: "t1",
      citations: MOCK_CITATIONS,
    })!;
    expect(trace.session_id).toBe("s1");
    expect(trace.turn_id).toBe("t1");
    expect(trace.mode).toBe("multi");
    expect(trace.route).toBe("comparison");
    expect(trace.reasoning).toMatch(/weighs two approaches/);
    expect(trace.agents_dispatched.map((d) => d.agent)).toEqual(["academic", "practitioner", "factcheck"]);
    expect(trace.traces.map((t) => t.agent_type)).toEqual(["coordinator", "academic", "practitioner", "factcheck"]);
    expect(traceStepCount(trace)).toBe(5);

    const academic = trace.traces[1];
    expect(academic.iterations[0]).toMatchObject({
      iteration: 1,
      action: { type: "search", params: { sources: ["arxiv", "wikipedia"] } },
      result: { results_count: 6, duration_ms: 1180 },
      confidence_before: 0,
      confidence_after: 0.78,
    });
    // Citations from the sources the step searched.
    expect(academic.iterations[0].citation_ids).toEqual([1, 3]);
    expect(academic.tools_used).toEqual(["search"]);

    const factcheck = trace.traces[3];
    expect(factcheck.iterations.map((i) => [i.confidence_before, i.confidence_after])).toEqual([
      [0, 1],
      [1, 0.75],
    ]);
    expect(factcheck.iterations[1].action.params).toMatchObject({ from_agent: "practitioner" });
    expect(factcheck.total_duration_ms).toBe(880 + 1030);

    // The dispatch itself links to no citation.
    expect(trace.traces[0].iterations[0].action.type).toBe("dispatch");
    expect(trace.traces[0].iterations[0].citation_ids).toEqual([]);
  });

  it("a coordinator-only run says it answered alone", () => {
    const trace = buildTraceFromEvents(
      [
        ev("thinking", { iteration: 1, reasoning: "Searching first." }),
        ev("action", { iteration: 1, action: "search", sources: ["reddit"] }),
        ev("action_complete", { iteration: 1, action: "search", results_count: 4, duration_ms: 900 }),
        ev("evaluation", { iteration: 1, confidence: 0.6, gaps: [] }),
        ev("thinking", { iteration: 2, reasoning: "Enough to answer." }),
      ],
      { citations: MOCK_CITATIONS, summary: { iterations: 2, confidence: 0.62, insufficient: false, tools_used: ["search"], stop_reason: "" } },
    )!;
    expect(trace.mode).toBe("single");
    expect(trace.agents_dispatched).toEqual([
      { agent: "coordinator", reason: expect.stringMatching(/without specialists/) },
    ]);
    const [run] = trace.traces;
    expect(run.final_confidence).toBe(0.62);
    expect(run.iterations[1]).toMatchObject({
      action: { type: "synthesize" },
      result: { summary: "Decided the evidence answers the question" },
      confidence_before: 0.6,
      confidence_after: 0.6,
    });
    expect(run.iterations[0].citation_ids).toEqual([2]);
  });
});

describe("fetchAgentTrace", () => {
  it("loads the saved trace", async () => {
    const saved = { session_id: "s 1", turn_id: "t1", traces: [] };
    apiFetch.mockResolvedValue(saved);
    await expect(fetchAgentTrace("s 1", "t1")).resolves.toBe(saved);
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sessions/s%201/turns/t1/trace");
  });

  it("an answer without a trace is null; other failures are thrown", async () => {
    apiFetch.mockRejectedValueOnce(new ApiError(404, { detail: "No agent trace for this answer" }));
    await expect(fetchAgentTrace("s", "t")).resolves.toBeNull();
    apiFetch.mockRejectedValueOnce(new ApiError(500, {}));
    await expect(fetchAgentTrace("s", "t")).rejects.toBeInstanceOf(ApiError);
  });

  it("mock mode serves the mock team run, with findings", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");
    const trace = (await fetchAgentTrace("s", "t"))!;
    expect(apiFetch).not.toHaveBeenCalled();
    expect(trace.mode).toBe("multi");
    expect(trace.traces[1].findings?.key_claims?.length).toBeGreaterThan(0);
    expect(mockAgentTrace("a", "b").turn_id).toBe("b");
  });
});

describe("labels", () => {
  it("names the dispatch step and team runs", () => {
    expect(agentActionLabel("dispatch")).toBe("Assigning specialists");
    expect(agentActionLabel("run_python")).toBe("Using run python");
    expect(agentActionLabel(undefined)).toBe("Thinking");
    expect(listAgents(["academic", "practitioner", "factcheck"])).toBe("Academic, Practitioner and Fact-checker");
    expect(listAgents(["academic"])).toBe("Academic");
    expect(
      describeRunSummary({
        iterations: 5,
        confidence: 0.79,
        insufficient: false,
        tools_used: [],
        stop_reason: "",
        mode: "multi",
        agents: ["academic", "practitioner", "factcheck"],
      }),
    ).toBe("3 agents · 5 steps · 79% confident");
    expect(
      describeRunSummary({ iterations: 1, confidence: 0.3, insufficient: true, tools_used: [], stop_reason: "" }),
    ).toBe("1 step · 30% confident · limited evidence");
  });

  it("knows comparison questions", () => {
    expect(isComparisonQuestion("Kafka vs RabbitMQ for event sourcing")).toBe(true);
    expect(isComparisonQuestion("Compare Raft and Paxos")).toBe(true);
    expect(isComparisonQuestion("How do large language models work?")).toBe(false);
  });
});

describe("findCitationTarget", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("prefers the source's first marker in the answer", () => {
    document.body.innerHTML =
      '<article aria-label="Answer"><a data-citation-id="2" id="m">[2]</a></article>' +
      '<ul><li id="source-2"><button>Source 2</button></li></ul>';
    expect(findCitationTarget('article[aria-label="Answer"]', 2)?.id).toBe("m");
  });

  it("falls back to the evidence card when the answer never cites the source", () => {
    document.body.innerHTML =
      '<article aria-label="Answer"><a data-citation-id="1">[1]</a></article>' +
      '<ul><li id="source-8"><button>Source 8</button></li></ul>';
    expect(findCitationTarget('article[aria-label="Answer"]', 8)?.textContent).toBe("Source 8");
  });

  it("finds nothing when neither is on the page", () => {
    document.body.innerHTML = '<article aria-label="Answer"></article>';
    expect(findCitationTarget('article[aria-label="Answer"]', 3)).toBeNull();
  });
});
