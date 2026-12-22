/**
 * Mock mode: a multi-agent Deep research run, as the backend's coordinator
 * streams it for a comparison question. The mock SSE stream plays it back
 * with pauses, and the mock agent trace is built from the same events, so
 * the two always agree.
 */

export interface MockStep {
  event: string;
  data: Record<string, unknown>;
  /** Pause before this event, in ms. */
  wait?: number;
}

const CLAIM_ACADEMIC = "Transformers reach lower perplexity than RNNs at the same parameter count";
const CLAIM_PRACTITIONER = "Teams report transformer inference costs more memory than RNNs for long inputs";

const ACADEMIC_SOURCES = ["arxiv", "wikipedia"];
const PRACTITIONER_SOURCES = ["reddit", "hackernews", "duckduckgo"];

/** Questions that compare things go to the specialists (as on the backend). */
export function isComparisonQuestion(query: string): boolean {
  return /\b(vs\.?|versus|compare[sd]?|comparison|differences? between|better than|trade-?offs?)\b/i.test(
    query,
  );
}

export const MOCK_MULTI_AGENT_RUN: MockStep[] = [
  {
    event: "agent_thinking",
    wait: 400,
    data: {
      agent: "coordinator",
      iteration: 1,
      reasoning:
        "This question weighs two approaches against each other. Research papers and practitioners' experience both matter, so I'm assigning the academic and practitioner agents, and a fact-checker to verify what they find.",
    },
  },
  {
    event: "agent_action",
    wait: 300,
    data: {
      agent: "coordinator",
      iteration: 1,
      action: "dispatch",
      kind: "comparison",
      agents: [
        { agent: "academic", reason: "Papers and reference works: methods, results and theory." },
        { agent: "practitioner", reason: "Forums and the web: production experience and trade-offs." },
        { agent: "factcheck", reason: "Checks the key claims the other agents report." },
      ],
      sources: [...ACADEMIC_SOURCES, ...PRACTITIONER_SOURCES],
    },
  },
  {
    event: "agent_thinking",
    wait: 300,
    data: {
      agent: "academic",
      iteration: 1,
      reasoning: "Looking for papers that measure both architectures on the same benchmarks.",
    },
  },
  {
    event: "agent_thinking",
    wait: 150,
    data: {
      agent: "practitioner",
      iteration: 1,
      reasoning: "Searching forums for teams that moved from RNNs to transformers in production.",
    },
  },
  {
    event: "agent_action",
    wait: 150,
    data: {
      agent: "academic",
      iteration: 1,
      action: "search",
      queries: ["transformer vs rnn benchmark", "transformer language model perplexity"],
      sources: ACADEMIC_SOURCES,
    },
  },
  {
    event: "agent_action",
    wait: 150,
    data: {
      agent: "practitioner",
      iteration: 1,
      action: "search",
      queries: ["transformer vs rnn production", "lstm to transformer migration"],
      sources: PRACTITIONER_SOURCES,
    },
  },
  { event: "source_complete", wait: 250, data: { source: "arxiv", results_count: 4, latency_ms: 620 } },
  { event: "source_complete", wait: 150, data: { source: "wikipedia", results_count: 2, latency_ms: 180 } },
  {
    event: "agent_action_complete",
    wait: 100,
    data: {
      agent: "academic",
      iteration: 1,
      action: "search",
      results_count: 6,
      duration_ms: 1180,
      summary: "Searched: 6 new results (14 passages) from arxiv, wikipedia",
    },
  },
  {
    event: "agent_evaluation",
    wait: 100,
    data: { agent: "academic", iteration: 1, confidence: 0.78, gaps: [], decision: "synthesize" },
  },
  { event: "source_complete", wait: 200, data: { source: "reddit", results_count: 5, latency_ms: 450 } },
  { event: "source_complete", wait: 150, data: { source: "hackernews", results_count: 3, latency_ms: 280 } },
  { event: "source_complete", wait: 150, data: { source: "duckduckgo", results_count: 8, latency_ms: 320 } },
  {
    event: "agent_action_complete",
    wait: 100,
    data: {
      agent: "practitioner",
      iteration: 1,
      action: "search",
      results_count: 16,
      duration_ms: 1640,
      summary: "Searched: 16 new results (21 passages) from duckduckgo, hackernews, reddit",
    },
  },
  {
    event: "agent_evaluation",
    wait: 100,
    data: {
      agent: "practitioner",
      iteration: 1,
      confidence: 0.71,
      gaps: ["Few reports on serving costs"],
      decision: "synthesize",
    },
  },
  {
    event: "agent_action_complete",
    wait: 150,
    data: {
      agent: "coordinator",
      iteration: 1,
      action: "dispatch",
      results_count: 35,
      duration_ms: 1720,
      summary: "Academic: 78% confident, 14 passages · Practitioner: 71% confident, 21 passages",
    },
  },
  {
    event: "agent_thinking",
    wait: 250,
    data: {
      agent: "factcheck",
      iteration: 1,
      reasoning: "Checking the Academic agent's claim against primary sources.",
    },
  },
  {
    event: "agent_action",
    wait: 150,
    data: {
      agent: "factcheck",
      iteration: 1,
      action: "verify",
      claim: CLAIM_ACADEMIC,
      from_agent: "academic",
      sources: ["arxiv", "wikipedia"],
    },
  },
  {
    event: "agent_thinking",
    wait: 100,
    data: {
      agent: "factcheck",
      iteration: 2,
      reasoning: "Checking the Practitioner agent's claim against primary sources.",
    },
  },
  {
    event: "agent_action",
    wait: 100,
    data: {
      agent: "factcheck",
      iteration: 2,
      action: "verify",
      claim: CLAIM_PRACTITIONER,
      from_agent: "practitioner",
      sources: ["hackernews", "duckduckgo"],
    },
  },
  {
    event: "agent_action_complete",
    wait: 500,
    data: {
      agent: "factcheck",
      iteration: 1,
      action: "verify",
      results_count: 3,
      duration_ms: 880,
      summary: `Claim supported: "${CLAIM_ACADEMIC}"`,
    },
  },
  {
    event: "agent_evaluation",
    wait: 50,
    data: { agent: "factcheck", iteration: 1, confidence: 1, gaps: [], decision: "continue" },
  },
  {
    event: "agent_action_complete",
    wait: 200,
    data: {
      agent: "factcheck",
      iteration: 2,
      action: "verify",
      results_count: 2,
      duration_ms: 1030,
      summary: `Unclear: "${CLAIM_PRACTITIONER}"`,
    },
  },
  {
    event: "agent_evaluation",
    wait: 50,
    data: { agent: "factcheck", iteration: 2, confidence: 0.75, gaps: [], decision: "synthesize" },
  },
  {
    event: "agent_evaluation",
    wait: 200,
    data: { agent: "coordinator", iteration: 1, confidence: 0.79, gaps: [], decision: "synthesize" },
  },
];

/** `complete.agent` for the run above. */
export const MOCK_MULTI_AGENT_SUMMARY = {
  iterations: 5,
  confidence: 0.79,
  insufficient: false,
  tools_used: ["dispatch", "search", "verify"],
  stop_reason: "confident enough",
  mode: "multi",
  agents: ["academic", "practitioner", "factcheck"],
} as const;

/** What the specialists reported (the backend stores these with the trace). */
export const MOCK_FINDINGS = {
  academic: {
    key_claims: [CLAIM_ACADEMIC, "Attention lets transformers train on whole sequences in parallel"],
    sources_used: ACADEMIC_SOURCES,
    contradictions_found: [],
    gaps_identified: [],
  },
  practitioner: {
    key_claims: [CLAIM_PRACTITIONER],
    sources_used: PRACTITIONER_SOURCES,
    contradictions_found: ["Some teams still prefer RNNs on small devices"],
    gaps_identified: ["Few reports on serving costs"],
  },
  factcheck: {
    key_claims: [CLAIM_ACADEMIC],
    sources_used: ["arxiv", "wikipedia", "hackernews", "duckduckgo"],
    contradictions_found: [],
    gaps_identified: [CLAIM_PRACTITIONER],
  },
} as const;
