import type { RESEARCH_DEPTHS } from "@/lib/constants";
import type { AgentRunSummary } from "@/types/agent";

export type ResearchDepth = (typeof RESEARCH_DEPTHS)[number];

export type ResearchPhase =
  | "idle"
  /** Deep research: the agent is deciding its first step. */
  | "planning"
  | "decomposing"
  | "decomposed"
  | "searching"
  | "processing"
  | "storing"
  | "retrieving"
  | "cached"
  | "synthesizing"
  | "complete"
  | "error";

export interface ResearchRequest {
  query: string;
  sources: string[];
  depth: ResearchDepth;
}

export interface Citation {
  id: number;
  title: string;
  url: string;
  source_name: string;
  relevance_score: number;
}

export type SourceSearchStatus =
  | "waiting"
  | "searching"
  | "done"
  | "error"
  /** The answer was reused from an earlier search, so nothing was searched. */
  | "cached"
  /** The stream ended before this source reported back. */
  | "skipped";

export interface SourceStatus {
  name: string;
  displayName: string;
  status: SourceSearchStatus;
  resultsCount?: number;
  latencyMs?: number;
  error?: string;
}

export interface SSEEvent {
  event: string;
  data: unknown;
}

export interface StatusEventData {
  phase: Exclude<ResearchPhase, "idle" | "complete" | "error">;
  message?: string;
  sources_active?: number;
  /** Sent with phase "decomposed". */
  sub_queries?: string[];
}

export interface SourceCompleteEventData {
  source: string;
  results_count: number;
  latency_ms: number;
}

export interface SourceErrorEventData {
  source: string;
  error: string;
  circuit_breaker_open: boolean;
}

export interface TokenEventData {
  content: string;
  citations?: number[];
}

export interface CompleteEventData {
  session_id: string;
  sources_used: number;
  latency_ms: number;
  citations: Citation[];
  errors?: string[];
  /** Deep research: how the agent's run went. */
  agent?: AgentRunSummary;
  /** The saved answer (signed-in Deep research); null when nothing was saved.
   * Its agent trace is at /sessions/{id}/turns/{turn_id}/trace. */
  turn_id?: string | null;
}

export interface ErrorEventData {
  message: string;
  code: string;
}
