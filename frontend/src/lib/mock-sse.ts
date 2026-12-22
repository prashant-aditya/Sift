import type { Citation } from "@/types/research";
import {
  MOCK_MULTI_AGENT_RUN,
  MOCK_MULTI_AGENT_SUMMARY,
  isComparisonQuestion,
} from "@/lib/mock-agent-runs";

export function shouldUseMock(): boolean {
  return process.env.NEXT_PUBLIC_USE_MOCK === "true";
}

export const MOCK_CITATIONS: Citation[] = [
  {
    id: 1,
    title: "Understanding Large Language Models",
    url: "https://arxiv.org/abs/example1",
    source_name: "arxiv",
    relevance_score: 0.95,
  },
  {
    id: 2,
    title: "Discussion on LLM architectures",
    url: "https://reddit.com/r/MachineLearning/comments/example",
    source_name: "reddit",
    relevance_score: 0.87,
  },
  {
    id: 3,
    title: "Transformer Architecture Explained",
    url: "https://en.wikipedia.org/wiki/Transformer_(machine_learning_model)",
    source_name: "wikipedia",
    relevance_score: 0.82,
  },
  {
    id: 4,
    title: "HN: New advances in language models",
    url: "https://news.ycombinator.com/item?id=example",
    source_name: "hackernews",
    relevance_score: 0.78,
  },
  {
    id: 5,
    title: "Introduction to Neural Networks",
    url: "https://example.com/neural-networks",
    source_name: "duckduckgo",
    relevance_score: 0.75,
  },
];

const MOCK_ANSWER_TOKENS = [
  "Large",
  " Language",
  " Models",
  " (LLMs)",
  " are",
  " a",
  " class",
  " of",
  " deep",
  " learning",
  " models",
  " trained",
  " on",
  " vast",
  " amounts",
  " of",
  " text",
  " data",
  ".",
  " They",
  " use",
  " transformer",
  " architectures",
  " [1]",
  " to",
  " understand",
  " and",
  " generate",
  " human-like",
  " text",
  ".\n\n",
  "Key",
  " characteristics",
  " include",
  ":\n\n",
  "- ",
  "**Self-attention",
  " mechanisms**",
  " that",
  " allow",
  " the",
  " model",
  " to",
  " weigh",
  " the",
  " importance",
  " of",
  " different",
  " parts",
  " of",
  " the",
  " input",
  " [2]",
  "\n",
  "- ",
  "**Scale**:",
  " modern",
  " LLMs",
  " contain",
  " billions",
  " of",
  " parameters",
  " [3]",
  "\n",
  "- ",
  "**Transfer",
  " learning**:",
  " pre-trained",
  " models",
  " can",
  " be",
  " fine-tuned",
  " for",
  " specific",
  " tasks",
  " [4]",
  "\n\n",
  "The",
  " transformer",
  " architecture",
  ",",
  " introduced",
  " in",
  " the",
  ' "Attention',
  " Is",
  " All",
  " You",
  ' Need"',
  " paper",
  ",",
  " remains",
  " the",
  " foundation",
  " for",
  " most",
  " modern",
  " LLMs",
  " [5]",
  ".",
];

function formatSSE(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

const MOCK_SUB_QUERIES = [
  "transformer architecture attention",
  "large language model training data",
  "LLM scaling laws parameters",
];

/** Deep research in mock mode: what the ReAct agent streams. */
async function* generateMockAgentEvents(): AsyncGenerator<string> {
  const agent = "coordinator";
  yield formatSSE("status", { phase: "planning", session_id: "mock-session" });
  await sleep(500);

  yield formatSSE("agent_thinking", {
    agent,
    iteration: 1,
    reasoning:
      "The question covers how LLMs are built, trained and scaled. Splitting it into focused sub-questions first, so each part gets its own searches.",
  });
  await sleep(300);
  yield formatSSE("agent_action", { agent, iteration: 1, action: "decompose" });
  await sleep(500);
  yield formatSSE("status", { phase: "decomposed", sub_queries: MOCK_SUB_QUERIES });
  yield formatSSE("agent_action_complete", {
    agent,
    iteration: 1,
    action: "decompose",
    results_count: 3,
    duration_ms: 640,
    summary: `Split into 3 sub-questions: ${MOCK_SUB_QUERIES.join("; ")}`,
  });
  yield formatSSE("agent_evaluation", {
    agent,
    iteration: 1,
    confidence: 0,
    gaps: ["No evidence yet about transformer", "No evidence yet about training"],
    decision: "continue",
  });
  await sleep(400);

  yield formatSSE("agent_thinking", {
    agent,
    iteration: 2,
    reasoning:
      "Nothing gathered yet. Searching every sub-question across all sources to get a broad base of evidence.",
  });
  const sources = [
    { source: "duckduckgo", results_count: 8, latency_ms: 320 },
    { source: "reddit", results_count: 5, latency_ms: 450 },
    { source: "hackernews", results_count: 3, latency_ms: 280 },
    { source: "arxiv", results_count: 4, latency_ms: 620 },
    { source: "wikipedia", results_count: 2, latency_ms: 180 },
  ];
  yield formatSSE("agent_action", {
    agent,
    iteration: 2,
    action: "search",
    queries: MOCK_SUB_QUERIES,
    sources: sources.map((s) => s.source),
  });
  yield formatSSE("status", { phase: "searching", sources_active: 5, sub_queries_count: 3 });
  for (const src of sources) {
    await sleep(150 + Math.random() * 250);
    yield formatSSE("source_complete", src);
  }
  yield formatSSE("agent_action_complete", {
    agent,
    iteration: 2,
    action: "search",
    results_count: 22,
    duration_ms: 1840,
    summary: "Searched: 22 new results (31 passages) from arxiv, duckduckgo, hackernews, reddit, wikipedia",
  });
  yield formatSSE("agent_evaluation", {
    agent,
    iteration: 2,
    confidence: 0.58,
    gaps: ["Whether scaling laws still hold for the largest models"],
    decision: "continue",
  });
  await sleep(400);

  const claim = "Model quality improves predictably as parameters and training data grow";
  yield formatSSE("agent_thinking", {
    agent,
    iteration: 3,
    reasoning:
      "The answer leans on the scaling-law claim, and the forum posts disagree about it. Checking it against papers and Wikipedia before answering.",
  });
  yield formatSSE("agent_action", {
    agent,
    iteration: 3,
    action: "verify",
    claim,
    sources: ["arxiv", "wikipedia"],
  });
  await sleep(700);
  yield formatSSE("agent_action_complete", {
    agent,
    iteration: 3,
    action: "verify",
    results_count: 4,
    duration_ms: 910,
    summary: `Claim supported: "${claim}"`,
  });
  yield formatSSE("agent_evaluation", {
    agent,
    iteration: 3,
    confidence: 0.81,
    gaps: [],
    decision: "synthesize",
  });
  await sleep(300);

  yield formatSSE("status", { phase: "retrieving" });
  await sleep(300);
  yield formatSSE("status", { phase: "synthesizing" });
  await sleep(200);
  yield* mockAnswerTokens();

  await sleep(200);
  yield formatSSE("complete", {
    session_id: `mock-${Date.now()}`,
    sources_used: 22,
    latency_ms: 6100,
    citations: MOCK_CITATIONS,
    agent: {
      iterations: 3,
      confidence: 0.81,
      insufficient: false,
      tools_used: ["decompose", "search", "verify"],
      stop_reason: "confident enough",
    },
  });
}

/** Deep research on a comparison: the coordinator sends specialists. */
async function* generateMockMultiAgentEvents(): AsyncGenerator<string> {
  const sessionId = `mock-${Date.now()}`;
  yield formatSSE("status", { phase: "planning", session_id: sessionId });
  for (const step of MOCK_MULTI_AGENT_RUN) {
    if (step.wait) await sleep(step.wait);
    yield formatSSE(step.event, step.data);
    if (step.event === "agent_action" && step.data.action === "dispatch") {
      yield formatSSE("status", { phase: "searching", sources_active: 5, sub_queries_count: 0 });
    }
  }
  await sleep(300);
  yield formatSSE("status", { phase: "retrieving" });
  await sleep(300);
  yield formatSSE("status", { phase: "synthesizing" });
  await sleep(200);
  yield* mockAnswerTokens();

  await sleep(200);
  yield formatSSE("complete", {
    session_id: sessionId,
    turn_id: `mock-turn-${Date.now()}`,
    sources_used: 22,
    latency_ms: 7400,
    citations: MOCK_CITATIONS,
    agent: MOCK_MULTI_AGENT_SUMMARY,
  });
}

async function* mockAnswerTokens(): AsyncGenerator<string> {
  for (const token of MOCK_ANSWER_TOKENS) {
    await sleep(20 + Math.random() * 40);
    const citationMatch = token.match(/\[(\d+)\]/);
    yield formatSSE("token", {
      content: token,
      ...(citationMatch ? { citations: [parseInt(citationMatch[1])] } : {}),
    });
  }
}

async function* generateMockEvents(): AsyncGenerator<string> {
  yield formatSSE("status", {
    phase: "decomposing",
    message: "Analyzing your query and breaking it into sub-questions...",
  });
  await sleep(800);

  yield formatSSE("status", {
    phase: "searching",
    message: "Searching across sources...",
    sources_active: 5,
  });
  await sleep(400);

  const sources = [
    { source: "duckduckgo", results_count: 8, latency_ms: 320 },
    { source: "reddit", results_count: 5, latency_ms: 450 },
    { source: "hackernews", results_count: 3, latency_ms: 280 },
    { source: "arxiv", results_count: 4, latency_ms: 620 },
    { source: "wikipedia", results_count: 2, latency_ms: 180 },
  ];

  for (const src of sources) {
    await sleep(150 + Math.random() * 300);
    yield formatSSE("source_complete", src);
  }

  yield formatSSE("status", {
    phase: "processing",
    message: "Processing and ranking results...",
  });
  await sleep(600);

  yield formatSSE("status", {
    phase: "synthesizing",
    message: "Generating comprehensive answer...",
  });
  await sleep(300);

  for (const token of MOCK_ANSWER_TOKENS) {
    await sleep(20 + Math.random() * 40);
    const citationMatch = token.match(/\[(\d+)\]/);
    yield formatSSE("token", {
      content: token,
      ...(citationMatch
        ? { citations: [parseInt(citationMatch[1])] }
        : {}),
    });
  }

  await sleep(200);
  yield formatSSE("complete", {
    session_id: `mock-${Date.now()}`,
    sources_used: 5,
    latency_ms: 4200,
    citations: MOCK_CITATIONS,
  });
}

/** A mock SSE response; Deep research (`body.depth === "deep"`) streams
 * the agent's steps, and a Deep comparison sends the specialists. */
export function createMockResponse(body?: unknown): Response {
  const encoder = new TextEncoder();
  const request = (typeof body === "object" && body !== null ? body : {}) as {
    depth?: unknown;
    query?: unknown;
  };
  const deep = request.depth === "deep";
  const team = deep && typeof request.query === "string" && isComparisonQuestion(request.query);

  const stream = new ReadableStream<Uint8Array>({
    async start(controller) {
      try {
        const events = team
          ? generateMockMultiAgentEvents()
          : deep
            ? generateMockAgentEvents()
            : generateMockEvents();
        for await (const chunk of events) {
          controller.enqueue(encoder.encode(chunk));
        }
        controller.close();
      } catch {
        controller.close();
      }
    },
  });

  return new Response(stream, {
    status: 200,
    headers: {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
    },
  });
}
