import { ApiError, apiFetch } from "@/lib/api";
import { groupAgentSteps, type AgentStepView } from "@/lib/agents";
import {
  MOCK_FINDINGS,
  MOCK_MULTI_AGENT_RUN,
  MOCK_MULTI_AGENT_SUMMARY,
} from "@/lib/mock-agent-runs";
import { MOCK_CITATIONS, shouldUseMock } from "@/lib/mock-sse";
import type {
  AgentEvent,
  AgentRunSummary,
  AgentTraceIteration,
  AgentTraceRun,
  AgentType,
  DispatchedAgent,
  TurnTrace,
} from "@/types/agent";
import type { Citation } from "@/types/research";

/** The order a trace lists its agents (as the backend does). */
export const AGENT_ORDER: AgentType[] = ["coordinator", "academic", "practitioner", "factcheck"];

const ANSWERED_ALONE: DispatchedAgent = {
  agent: "coordinator",
  reason: "A focused question: researched it directly, without specialists.",
};

/** Steps that search: their sources tell which citations they produced. */
const SEARCHING = new Set(["search", "refine", "verify", "expand"]);

function actionParams(step: AgentStepView): Record<string, unknown> {
  const a = step.action;
  if (!a) return {};
  const params: Record<string, unknown> = {};
  if (a.queries?.length) params.queries = a.queries;
  if (a.sources?.length) params.sources = a.sources;
  if (a.claim) params.claim = a.claim;
  if (a.from_agent) params.from_agent = a.from_agent;
  if (a.topic) params.topic = a.topic;
  if (a.agents?.length) params.agents = a.agents;
  return params;
}

/** Citations from the sources a step searched (live events carry no URLs,
 * so this is by source; saved traces match by URL). */
function citationsFor(step: AgentStepView, citations: Citation[]): number[] {
  const action = step.action;
  if (!action || !SEARCHING.has(action.action) || !action.sources?.length) return [];
  const searched = new Set(action.sources);
  return citations.filter((c) => searched.has(c.source_name)).map((c) => c.id);
}

/**
 * A trace from the run's live events: used when nothing was saved (signed
 * out, mock mode) or the saved one can't be read. `null` without events.
 */
export function buildTraceFromEvents(
  events: AgentEvent[],
  {
    sessionId = "",
    turnId = "",
    citations = [],
    summary = null,
  }: {
    sessionId?: string | null;
    turnId?: string | null;
    citations?: Citation[];
    summary?: AgentRunSummary | null;
  } = {},
): TurnTrace | null {
  const steps = groupAgentSteps(events);
  if (steps.length === 0) return null;

  const dispatch = steps.find((s) => s.agent === "coordinator" && s.action?.action === "dispatch");
  const byAgent = new Map<AgentType, AgentStepView[]>();
  for (const step of steps) {
    const list = byAgent.get(step.agent) ?? [];
    list.push(step);
    byAgent.set(step.agent, list);
  }

  const traces: AgentTraceRun[] = AGENT_ORDER.filter((a) => byAgent.has(a)).map((agent) => {
    const list = [...(byAgent.get(agent) ?? [])].sort((a, b) => a.iteration - b.iteration);
    let before = 0;
    const iterations: AgentTraceIteration[] = list.map((step) => {
      const after = step.confidence ?? before;
      const iteration: AgentTraceIteration = {
        iteration: step.iteration,
        reasoning: step.reasoning,
        action: { type: step.action?.action ?? "synthesize", params: actionParams(step) },
        result: {
          summary: step.result?.summary ?? (step.action ? "" : "Decided the evidence answers the question"),
          results_count: step.result?.resultsCount ?? 0,
          duration_ms: step.result?.durationMs ?? 0,
          error: null,
        },
        confidence_before: before,
        confidence_after: after,
        citation_ids: citationsFor(step, citations),
      };
      before = after;
      return iteration;
    });
    const tools: string[] = [];
    for (const it of iterations) {
      if (it.action.type !== "synthesize" && !tools.includes(it.action.type)) tools.push(it.action.type);
    }
    return {
      agent_type: agent,
      total_iterations: iterations.length,
      total_duration_ms: iterations.reduce((sum, it) => sum + it.result.duration_ms, 0),
      final_confidence:
        agent === "coordinator" && summary ? summary.confidence : (iterations.at(-1)?.confidence_after ?? 0),
      tools_used: tools,
      iterations,
      findings: null,
      error: null,
    };
  });

  return {
    session_id: sessionId ?? "",
    turn_id: turnId ?? "",
    mode: summary?.mode ?? (dispatch ? "multi" : "single"),
    route: dispatch?.action?.kind ?? null,
    reasoning: dispatch?.reasoning ?? byAgent.get("coordinator")?.[0]?.reasoning ?? "",
    agents_dispatched: dispatch?.action?.agents?.length ? dispatch.action.agents : [ANSWERED_ALONE],
    traces,
  };
}

/** Mock mode: the multi-agent run from the mock stream, with findings. */
export function mockAgentTrace(sessionId: string, turnId: string): TurnTrace {
  const start = Date.now();
  const events = MOCK_MULTI_AGENT_RUN.filter((s) => s.event.startsWith("agent_")).map(
    (s, i) =>
      ({
        type: s.event.replace(/^agent_/, ""),
        data: s.data,
        at: start + i * 300,
      }) as unknown as AgentEvent,
  );
  const trace = buildTraceFromEvents(events, {
    sessionId,
    turnId,
    citations: MOCK_CITATIONS,
    summary: {
      ...MOCK_MULTI_AGENT_SUMMARY,
      tools_used: [...MOCK_MULTI_AGENT_SUMMARY.tools_used],
      agents: [...MOCK_MULTI_AGENT_SUMMARY.agents],
    },
  }) as TurnTrace;
  for (const run of trace.traces) {
    const findings = MOCK_FINDINGS[run.agent_type as keyof typeof MOCK_FINDINGS];
    if (findings) {
      run.findings = {
        key_claims: [...findings.key_claims],
        sources_used: [...findings.sources_used],
        contradictions_found: [...findings.contradictions_found],
        gaps_identified: [...findings.gaps_identified],
        confidence: run.final_confidence,
      };
    }
  }
  return trace;
}

/**
 * The saved trace of one answer; `null` when it has none (the answer came
 * from Quick or Standard research, or was saved before traces existed).
 */
export async function fetchAgentTrace(sessionId: string, turnId: string): Promise<TurnTrace | null> {
  if (shouldUseMock()) return mockAgentTrace(sessionId, turnId);
  try {
    return await apiFetch<TurnTrace>(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/turns/${encodeURIComponent(turnId)}/trace`,
    );
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

/** How many steps a trace took, across every agent. */
/**
 * Where focus goes after a trace citation chip is picked: the first marker
 * for that source in the answer, else (when the answer lists the source but
 * never cites it inline) its card in the evidence panel, if that is shown.
 */
export function findCitationTarget(answerSelector: string, id: number): HTMLElement | null {
  const marker = document.querySelector<HTMLElement>(`${answerSelector} [data-citation-id="${id}"]`);
  if (marker) return marker;
  const card = document.querySelector<HTMLElement>(`#source-${id} button`);
  if (!card) return null;
  return (card.checkVisibility?.() ?? true) ? card : null;
}

export function traceStepCount(trace: TurnTrace): number {
  return trace.traces.reduce((n, run) => n + run.iterations.length, 0);
}
