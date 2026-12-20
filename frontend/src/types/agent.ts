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

/** What the agent did in one step. "synthesize" only ever appears as a plan. */
export type AgentActionType =
  | "decompose"
  | "search"
  | "refine"
  | "verify"
  | "expand"
  | "recall";

interface AgentEventBase {
  agent: AgentType;
  /** 1-based step number; every event of one step shares it. */
  iteration?: number;
}

export interface AgentThinkingEventData extends AgentEventBase {
  reasoning: string;
}

export interface AgentActionEventData extends AgentEventBase {
  action: AgentActionType;
  sources?: string[];
  queries?: string[];
  /** verify: the claim being checked. */
  claim?: string;
  /** expand: the related topic. */
  topic?: string;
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
}
