"use client";

import { useState, useCallback, useRef } from "react";
import { useSSE } from "./useSSE";
import { sseUrl } from "@/lib/api";
import { notifySessionsChanged } from "@/lib/sessions";
import { executeSuggestionPath } from "@/lib/suggestions";
import { SOURCE_MAP, SOURCES } from "@/lib/constants";
import { sourceDisplayName } from "@/hooks/useSources";
import type {
  ResearchPhase,
  ResearchDepth,
  Citation,
  SourceStatus,
  SourceSearchStatus,
  StatusEventData,
  SourceCompleteEventData,
  SourceErrorEventData,
  TokenEventData,
  CompleteEventData,
  ErrorEventData,
} from "@/types/research";
import type {
  AgentActionEventData,
  AgentEvent,
  AgentRunSummary,
} from "@/types/agent";

interface UseResearchReturn {
  phase: ResearchPhase;
  tokens: string;
  citations: Citation[];
  sourceStatuses: SourceStatus[];
  sessionId: string | null;
  /** The saved answer (signed-in Deep research), for its agent trace. */
  turnId: string | null;
  agentEvents: AgentEvent[];
  /** Deep research: how the agent's run went (from `complete`). */
  agentSummary: AgentRunSummary | null;
  /** The focused searches the question was split into (from "decomposed"). */
  subQueries: string[];
  error: string | null;
  isStreaming: boolean;
  startResearch: (
    query: string,
    sources: string[],
    depth: ResearchDepth,
  ) => void;
  startFollowUp: (
    sessionId: string,
    query: string,
    depth?: ResearchDepth,
  ) => void;
  /** Run a proactive suggestion: streams like research, saved as "proactive". */
  startSuggestion: (
    suggestionId: string,
    sources: string[],
    depth: ResearchDepth,
  ) => void;
  reset: () => void;
}

function normalizeSourceName(name: string): string {
  const n = name.trim().toLowerCase();
  if (n === "ddg") return "duckduckgo";
  if (n === "hn") return "hackernews";
  if (n === "wiki") return "wikipedia";
  return n;
}

function buildInitialSourceStatuses(sourceNames: string[]): SourceStatus[] {
  return sourceNames.map((name) => {
    const normalized = normalizeSourceName(name);
    const config =
      SOURCE_MAP[normalized] ?? SOURCES.find((s) => s.name === normalized);
    return {
      name: normalized,
      displayName:
        config?.displayName ?? sourceDisplayName(normalized) ?? normalized,
      status: "waiting" as const,
    };
  });
}

const PENDING: ReadonlySet<SourceSearchStatus> = new Set([
  "waiting",
  "searching",
]);

/** Settle every source that never reported, so no pill spins forever. */
/** Shown when the stream ends without an answer or an error from the server. */
export const CONNECTION_LOST_MESSAGE =
  "Lost the connection to the research server before the answer finished. Please try again.";

export function settlePendingSources(
  statuses: SourceStatus[],
  status: "cached" | "skipped",
): SourceStatus[] {
  if (!statuses.some((s) => PENDING.has(s.status))) return statuses;
  return statuses.map((s) => (PENDING.has(s.status) ? { ...s, status } : s));
}

function parseEventData<T>(raw: string): T {
  return JSON.parse(raw) as T;
}

const AGENT_EVENT_TYPES: Record<string, AgentEvent["type"]> = {
  agent_thinking: "thinking",
  agent_action: "action",
  agent_action_complete: "action_complete",
  agent_evaluation: "evaluation",
};

/** An `agent_*` SSE event, stamped with when it arrived; `null` when it
 * isn't one or its data is unusable. */
export function parseAgentEvent(
  eventType: string,
  raw: string,
  at: number = Date.now(),
): AgentEvent | null {
  const type = AGENT_EVENT_TYPES[eventType];
  if (!type) return null;
  let data: unknown;
  try {
    data = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!data || typeof data !== "object") return null;
  return { type, data, at } as AgentEvent;
}

export function useResearch(): UseResearchReturn {
  const [phase, setPhase] = useState<ResearchPhase>("idle");
  const [tokens, setTokens] = useState("");
  const [citations, setCitations] = useState<Citation[]>([]);
  const [sourceStatuses, setSourceStatuses] = useState<SourceStatus[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turnId, setTurnId] = useState<string | null>(null);
  const [agentEvents, setAgentEvents] = useState<AgentEvent[]>([]);
  const [agentSummary, setAgentSummary] = useState<AgentRunSummary | null>(null);
  // Deep research: the agent says which sources each step searches, so
  // only those show as searching.
  const agentModeRef = useRef(false);
  const [subQueries, setSubQueries] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const tokensRef = useRef("");
  // Set when the run ends with "complete" or "error"; a stream that closes
  // before either lost its connection (or the server stopped mid-run).
  const endedRef = useRef(false);

  const handleEvent = useCallback((event: { event: string; data: string }) => {
      const { event: eventType, data: raw } = event;

      switch (eventType) {
        case "status": {
          const payload = parseEventData<StatusEventData>(raw);
          if (payload.phase === "planning") agentModeRef.current = true;
          setPhase(payload.phase);
          if (Array.isArray(payload.sub_queries)) {
            setSubQueries(payload.sub_queries.filter((q) => typeof q === "string"));
          }

          if (payload.phase === "searching" && !agentModeRef.current) {
            setSourceStatuses((prev) =>
              prev.map((s) =>
                s.status === "waiting" ? { ...s, status: "searching" } : s,
              ),
            );
        } else if (payload.phase === "cached") {
          setSourceStatuses((prev) => settlePendingSources(prev, "cached"));
          }
          break;
        }

        case "source_complete": {
          const payload = parseEventData<SourceCompleteEventData>(raw);
          setSourceStatuses((prev) =>
            prev.map((s) =>
              s.name === payload.source
                ? {
                    ...s,
                    status: "done",
                    resultsCount: payload.results_count,
                    latencyMs: payload.latency_ms,
                  }
                : s,
            ),
          );
          break;
        }

        case "source_error": {
          const payload = parseEventData<SourceErrorEventData>(raw);
          setSourceStatuses((prev) =>
            prev.map((s) =>
              s.name === payload.source
                ? { ...s, status: "error", error: payload.error }
                : s,
            ),
          );
          break;
        }

        case "token": {
          const payload = parseEventData<TokenEventData>(raw);
          tokensRef.current += payload.content;
          setTokens(tokensRef.current);
          break;
        }

        case "complete": {
          const payload = parseEventData<CompleteEventData>(raw);
          endedRef.current = true;
          setPhase("complete");
        setSourceStatuses((prev) => settlePendingSources(prev, "skipped"));
          setCitations(payload.citations);
          setSessionId(payload.session_id);
          setTurnId(payload.turn_id ?? null);
          setAgentSummary(payload.agent ?? null);
          // A signed-in run saved (or extended) a session: refresh the sidebar.
          if (payload.session_id) notifySessionsChanged();
          break;
        }

        case "error": {
          const payload = parseEventData<ErrorEventData>(raw);
          endedRef.current = true;
          setPhase("error");
          setSourceStatuses((prev) => settlePendingSources(prev, "skipped"));
          setError(payload.message || CONNECTION_LOST_MESSAGE);
          break;
        }

        case "agent_thinking":
        case "agent_action":
        case "agent_action_complete":
        case "agent_evaluation": {
          const agentEvent = parseAgentEvent(eventType, raw);
          if (!agentEvent) break;
          agentModeRef.current = true;
          setAgentEvents((prev) => [...prev, agentEvent]);
          if (agentEvent.type === "action") {
            const searched = new Set(
              ((agentEvent.data as AgentActionEventData).sources ?? []).map(
                normalizeSourceName,
              ),
            );
            if (searched.size > 0) {
              setSourceStatuses((prev) =>
                prev.map((s) =>
                  s.status === "waiting" && searched.has(s.name)
                    ? { ...s, status: "searching" }
                    : s,
                ),
              );
            }
          }
          break;
        }
      }
  }, []);

  const {
    start: sseStart,
    abort: sseAbort,
    isConnected,
  } = useSSE({
    url: "",
    method: "POST",
    onEvent: handleEvent,
    // Keep a phase the request already set (Deep research starts at "planning").
    onOpen: () => setPhase((p) => (p === "idle" ? "decomposing" : p)),
    onClose: () => {
      if (endedRef.current) return;
      endedRef.current = true;
      setPhase("error");
      setSourceStatuses((prev) => settlePendingSources(prev, "skipped"));
      setError(CONNECTION_LOST_MESSAGE);
    },
  });

  const resetState = useCallback(() => {
    setPhase("idle");
    setTokens("");
    setCitations([]);
    setSourceStatuses([]);
    setSessionId(null);
    setTurnId(null);
    setAgentEvents([]);
    setAgentSummary(null);
    setSubQueries([]);
    setError(null);
    endedRef.current = false;
    tokensRef.current = "";
    agentModeRef.current = false;
  }, []);

  const startResearch = useCallback(
    (query: string, sources: string[], depth: ResearchDepth) => {
      sseAbort();
      resetState();

      setSourceStatuses(buildInitialSourceStatuses(sources));
      setPhase(depth === "deep" ? "planning" : "decomposing");

      sseStart({
        url: sseUrl("/api/v1/research"),
        body: { query, sources, depth },
      });
    },
    [sseStart, sseAbort, resetState],
  );

  const startFollowUp = useCallback(
    (sid: string, query: string, depth?: ResearchDepth) => {
      sseAbort();

      setTokens("");
      setCitations([]);
      setTurnId(null);
      setAgentEvents([]);
      setAgentSummary(null);
      setSubQueries([]);
      setError(null);
      endedRef.current = false;
      tokensRef.current = "";
      agentModeRef.current = false;
      setPhase(depth === "deep" ? "planning" : "decomposing");

      sseStart({
        url: sseUrl(`/api/v1/research/${sid}/followup`),
        body: depth ? { query, depth } : { query },
      });
    },
    [sseStart, sseAbort],
  );

  const startSuggestion = useCallback(
    (suggestionId: string, sources: string[], depth: ResearchDepth) => {
      sseAbort();
      resetState();

      setSourceStatuses(buildInitialSourceStatuses(sources));
      setPhase(depth === "deep" ? "planning" : "decomposing");

      sseStart({
        url: sseUrl(executeSuggestionPath(suggestionId)),
        body: { sources, depth },
      });
    },
    [sseStart, sseAbort, resetState],
  );

  const reset = useCallback(() => {
    sseAbort();
    resetState();
  }, [sseAbort, resetState]);

  return {
    phase,
    tokens,
    citations,
    sourceStatuses,
    sessionId,
    turnId,
    agentEvents,
    agentSummary,
    subQueries,
    error,
    isStreaming: isConnected,
    startResearch,
    startFollowUp,
    startSuggestion,
    reset,
  };
}
