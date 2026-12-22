/**
 * The research agent's live events (Deep research only), as the backend's
 * ReAct loop sends them: `agent_thinking`, `agent_action`,
 * `agent_action_complete` and `agent_evaluation`.
 */
export type AgentType =
  | "coordinator"
  | "academic"
  | "practitioner"
  | "factcheck";

/** What the agent did in one step. "synthesize" only ever appears as a
 * plan; "dispatch" is the coordinator handing the question to specialists. */
export type AgentActionType =
  | "dispatch"
  | "decompose"
  | "search"
  | "refine"
  | "verify"
  | "expand"
  | "recall"
  // A tool added on the server with AGENT_EXTRA_TOOLS (e.g. "run_python").
  | (string & {});

interface AgentEventBase {
  agent: AgentType;
  /** 1-based step number; every event of one step shares it. */
  iteration?: number;
}

export interface AgentThinkingEventData extends AgentEventBase {
  reasoning: string;
}

/** A specialist the coordinator handed the question to, and why. */
export interface DispatchedAgent {
  agent: AgentType;
  reason: string;
}

/** The kind of question the coordinator saw; it decides who researches. */
export type QuestionKind = "simple" | "comparison" | "theory" | "implementation";

export interface AgentActionEventData extends AgentEventBase {
  action: AgentActionType;
  sources?: string[];
  queries?: string[];
  /** verify: the claim being checked. */
  claim?: string;
  /** verify (fact-checker): the specialist whose claim it is. */
  from_agent?: AgentType;
  /** expand: the related topic. */
  topic?: string;
  /** dispatch: the specialists sent, and why. */
  agents?: DispatchedAgent[];
  /** dispatch: the kind of question. */
  kind?: QuestionKind;
}

export interface AgentActionCompleteEventData extends AgentEventBase {
  action: string;
  results_count: number;
  duration_ms: number;
  /** One line on what the step found. */
  summary?: string;
}

export interface AgentEvaluationEventData extends AgentEventBase {
  /** 0–1. */
  confidence: number;
  gaps: string[];
  decision?: "continue" | "synthesize";
}

type AgentEventPayload =
  | { type: "thinking"; data: AgentThinkingEventData }
  | { type: "action"; data: AgentActionEventData }
  | { type: "action_complete"; data: AgentActionCompleteEventData }
  | { type: "evaluation"; data: AgentEvaluationEventData };

/** An agent event with the time (ms since epoch) it reached the browser. */
export type AgentEvent = AgentEventPayload & { at: number };

/** The `agent` object on a Deep run's `complete` event. */
export interface AgentRunSummary {
  iterations: number;
  confidence: number;
  /** The answer came from too little evidence and carries a disclaimer. */
  insufficient: boolean;
  tools_used: string[];
  stop_reason: string;
  /** "multi" when specialists researched; "single" for the coordinator alone. */
  mode?: "single" | "multi";
  /** Who took part: the specialists, or just the coordinator. */
  agents?: AgentType[];
}

/* ------------------------------------------------------------------ */
/* Agent traces: GET /api/v1/sessions/{id}/turns/{turn_id}/trace       */
/* ------------------------------------------------------------------ */

/** One step of one agent: reasoning → action → result → confidence. */
export interface AgentTraceIteration {
  iteration: number;
  reasoning: string;
  action: { type: string; params: Record<string, unknown> };
  result: {
    summary: string;
    results_count: number;
    duration_ms: number;
    error?: string | null;
  };
  confidence_before: number;
  confidence_after: number;
  /** Citations in the answer that came from what this step found. */
  citation_ids: number[];
}

/** What a specialist reported back to the coordinator. */
export interface AgentTraceFindings {
  key_claims?: string[];
  confidence?: number;
  sources_used?: string[];
  contradictions_found?: string[];
  gaps_identified?: string[];
  stop_reason?: string;
}

export interface AgentTraceRun {
  agent_type: AgentType;
  total_iterations: number;
  total_duration_ms: number;
  final_confidence: number;
  tools_used: string[];
  iterations: AgentTraceIteration[];
  findings?: AgentTraceFindings | null;
  /** The agent failed or ran out of time; the answer went on without it. */
  error?: string | null;
}

/** Every decision the research agents made for one answer. */
export interface TurnTrace {
  session_id: string;
  turn_id: string;
  mode: "single" | "multi";
  route?: QuestionKind | null;
  /** Why the coordinator chose this team. */
  reasoning: string;
  agents_dispatched: DispatchedAgent[];
  traces: AgentTraceRun[];
}
