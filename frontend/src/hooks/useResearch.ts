"use client";

import { useState, useCallback, useRef } from "react";
import { useSSE } from "./useSSE";
import { sseUrl } from "@/lib/api";
import { notifySessionsChanged } from "@/lib/sessions";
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
import type { AgentEvent } from "@/types/agent";

interface UseResearchReturn {
  phase: ResearchPhase;
  tokens: string;
  citations: Citation[];
  sourceStatuses: SourceStatus[];
  sessionId: string | null;
  agentEvents: AgentEvent[];
  /** The focused searches the question was split into (from "decomposed"). */
  subQueries: string[];
  error: string | null;
  isStreaming: boolean;
  startResearch: (
    query: string,
    sources: string[],
    depth: ResearchDepth,
  ) => void;
  startFollowUp: (sessionId: string, query: string) => void;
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

export function useResearch(): UseResearchReturn {
  const [phase, setPhase] = useState<ResearchPhase>("idle");
  const [tokens, setTokens] = useState("");
  const [citations, setCitations] = useState<Citation[]>([]);
  const [sourceStatuses, setSourceStatuses] = useState<SourceStatus[]>([]);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [agentEvents, setAgentEvents] = useState<AgentEvent[]>([]);
  const [subQueries, setSubQueries] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const tokensRef = useRef("");

  const handleEvent = useCallback((event: { event: string; data: string }) => {
      const { event: eventType, data: raw } = event;

      switch (eventType) {
        case "status": {
          const payload = parseEventData<StatusEventData>(raw);
          setPhase(payload.phase);
          if (Array.isArray(payload.sub_queries)) {
            setSubQueries(payload.sub_queries.filter((q) => typeof q === "string"));
          }

          if (payload.phase === "searching") {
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
          setPhase("complete");
        setSourceStatuses((prev) => settlePendingSources(prev, "skipped"));
          setCitations(payload.citations);
          setSessionId(payload.session_id);
          // A signed-in run saved (or extended) a session: refresh the sidebar.
          if (payload.session_id) notifySessionsChanged();
          break;
        }

        case "error": {
          const payload = parseEventData<ErrorEventData>(raw);
          setPhase("error");
        setSourceStatuses((prev) => settlePendingSources(prev, "skipped"));
          setError(payload.message);
          break;
        }

        case "agent_thinking": {
          const data = parseEventData<AgentEvent["data"]>(raw);
          setAgentEvents((prev) => [
            ...prev,
            { type: "thinking", data } as AgentEvent,
          ]);
          break;
        }

        case "agent_action": {
          const data = parseEventData<AgentEvent["data"]>(raw);
          setAgentEvents((prev) => [
            ...prev,
            { type: "action", data } as AgentEvent,
          ]);
          break;
        }

        case "agent_action_complete": {
          const data = parseEventData<AgentEvent["data"]>(raw);
          setAgentEvents((prev) => [
            ...prev,
            { type: "action_complete", data } as AgentEvent,
          ]);
          break;
        }

        case "agent_evaluation": {
          const data = parseEventData<AgentEvent["data"]>(raw);
          setAgentEvents((prev) => [
            ...prev,
            { type: "evaluation", data } as AgentEvent,
          ]);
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
    onOpen: () => setPhase("decomposing"),
    onClose: () => {},
  });

  const resetState = useCallback(() => {
    setPhase("idle");
    setTokens("");
    setCitations([]);
    setSourceStatuses([]);
    setSessionId(null);
    setAgentEvents([]);
    setSubQueries([]);
    setError(null);
    tokensRef.current = "";
  }, []);

  const startResearch = useCallback(
    (query: string, sources: string[], depth: ResearchDepth) => {
      sseAbort();
      resetState();

      setSourceStatuses(buildInitialSourceStatuses(sources));
      setPhase("decomposing");

      sseStart({
        url: sseUrl("/api/v1/research"),
        body: { query, sources, depth },
      });
    },
    [sseStart, sseAbort, resetState],
  );

  const startFollowUp = useCallback(
    (sid: string, query: string) => {
      sseAbort();

      setTokens("");
      setCitations([]);
      setAgentEvents([]);
      setSubQueries([]);
      setError(null);
      tokensRef.current = "";
      setPhase("decomposing");

      sseStart({
        url: sseUrl(`/api/v1/research/${sid}/followup`),
        body: { query },
      });
    },
    [sseStart, sseAbort],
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
    agentEvents,
    subQueries,
    error,
    isStreaming: isConnected,
    startResearch,
    startFollowUp,
    reset,
  };
}
