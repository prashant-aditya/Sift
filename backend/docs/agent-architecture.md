# Agent architecture

How Sift's Deep research works: one research agent that decides its own next step, a team of specialist agents for comparisons, how they score their confidence, and the proactive agent that suggests research. Written for engineers joining the backend team. Code lives in `app/agents/`.

- [Why agents](#why-agents)
- [Where agents run](#where-agents-run)
- [The ReAct loop](#the-react-loop)
- [Tools and the registry](#tools-and-the-registry)
- [Confidence scoring](#confidence-scoring)
- [Multi-agent coordination](#multi-agent-coordination)
- [Events and traces](#events-and-traces)
- [Proactive intelligence](#proactive-intelligence)
- [When things fail](#when-things-fail)
- [Performance](#performance)
- [Settings](#settings)
- [Code map](#code-map)

## Why agents

Quick and Standard research run a fixed pipeline: split the question, search every source once, ingest, retrieve, answer. That is fast and predictable, but it can't react to what it finds. If the first searches come back thin or off-topic, the answer is thin. If two sources disagree, nobody checks.

Deep research replaces the fixed order with an agent that looks at the evidence after every step and decides what to do next: search more, reword a search that found little, check a claim against primary sources, look in the user's past research, follow a related topic, or stop and answer. It stops when it is confident, not when the steps run out.

Three rules keep this predictable:

1. **The model proposes; the code decides.** Every proposed step passes a check (`ReActLoop._check`). An unusable proposal (unknown action, repeated search, stopping with no evidence) is replaced by a fixed policy. With no model key at all, the agent runs on that policy alone.
2. **Budgets are hard.** At most 8 iterations and 150 s per run. Each model call gets at most 20 s and never more than the time left.
3. **Agents reuse the pipeline.** Sources are searched with the same `safe_search`, results go through the same ingestion into the same session collection, and the answer comes from the same retriever and synthesizer. An agent run saves, caches and builds the knowledge graph exactly like any other run. `tests/test_agents/test_agent_suite.py::test_agent_reuses_infrastructure` checks this.

## Where agents run

```mermaid
flowchart LR
    Q[POST /research<br/>or /followup] --> O{depth}
    O -- quick / standard --> P[Fixed pipeline]
    O -- deep --> C[ResearchCoordinator]
    C --> R{route}
    R -- simple --> L[ReAct loop<br/>coordinator]
    R -- comparison --> T[Academic + Practitioner<br/>then Fact-check]
    R -- theory --> A[Academic]
    R -- implementation --> PR[Practitioner]
    L --> S[Synthesize]
    T --> S
    A --> S
    PR --> S
    S --> E[SSE: tokens, complete]
    S --> DB[(turn + agent_traces)]
```

`ResearchOrchestrator.research()` sends `depth="deep"` to `_run_agent_pipeline` when `AGENT_MODE_ENABLED` is on. Deep runs never read the answer cache (the point is fresh research) but store their answer like any run.

## The ReAct loop

`app/agents/react_loop.py`. One iteration is Reason → Act → Observe → Evaluate:

```mermaid
stateDiagram-v2
    [*] --> Reason
    Reason --> Check: model proposes a step
    Check --> Act: usable
    Check --> Policy: unusable or no model
    Policy --> Act
    Act --> Observe: tool result
    Observe --> Evaluate
    Evaluate --> Reason: confidence 0.4–0.75 and budget left
    Evaluate --> Synthesize: confidence > 0.75
    Evaluate --> Synthesize: last iteration
    Reason --> Synthesize: model chose to answer (and may)
    Synthesize --> [*]
```

- **Reason.** The model gets the question (with the earlier questions for a follow-up), the sources it may use, and a summary of the state: what was searched, how many passages, the confidence, the gaps. It answers in JSON: `{"action", "reasoning", "params"}`. Prompt: `AGENT_REASONING_SYSTEM_PROMPT` in `app/core/prompts.py`; the tool list in it comes from the registry.
- **Check.** `_check` refuses to decompose twice, repeat a search already run on the same sources, recall when signed out or twice, verify without a claim, expand without a topic, or stop with no evidence or confidence under 0.4 while iterations are left. A refused step is replaced by the policy step.
- **Policy** (`_policy`), used when the model can't help: decompose; search every sub-question not yet searched; if fewer than 3 passages came back, refine with shorter keywords; recall past research (signed in); search the key terms of each gap; answer.
- **Act.** `decompose` and `synthesize` are run by the loop itself; every other action runs a registered tool through `AgentToolRegistry.execute`.
- **Observe.** The tool's passages, searches, verdicts and tags are folded into `AgentState`, and a `CompletedStep` is added to the audit trail (reasoning, action, result, confidence before and after, source URLs).
- **Evaluate.** `AgentEvaluator` scores the evidence (next section). Above 0.75 the loop answers.
- **Synthesize.** The gathered passages are ranked by the hybrid retriever (BM25 + dense, session collection) and the synthesizer writes the cited answer. Below 0.4 confidence the answer starts with a "Limited evidence" note (`AGENT_INSUFFICIENT_DISCLAIMER`).

Stop reasons (in `complete.agent.stop_reason` and the trace): `confident enough`, `agent chose to answer`, `iteration budget reached`, `time budget reached`.

**State** (`app/agents/state.py`): `AgentState` holds the question, sub-questions, searches per source, gathered passages, verdicts, confidence, gaps and completed steps. `focus_query` and `topic` let follow-ups search with the earlier questions in mind; up to 12 passages from earlier turns seed a follow-up so the agent starts from what the session already knows.

## Tools and the registry

`app/agents/tools.py`. A tool is a class with a `name`, a `description` (shown to the model, including its params) and an async `run(params, state, env) -> ToolResult`.

| Tool | What it does | Built on |
|---|---|---|
| `search` | 1–4 keyword queries over chosen sources (default: the user's sources) | `safe_search`, ingestion, session collection |
| `refine` | Rewords a search that found little and runs it on the same sources | same as search |
| `verify` | Checks one claim against reference-leaning sources (Wikipedia, arXiv, Stack Overflow first); verdict supported / contradicted / unclear | search + a low-temperature model check (`AGENT_VERIFY_SYSTEM_PROMPT`); a keyword check without a model |
| `recall` | Passages from the user's other sessions | `KnowledgeMemory.recall` |
| `expand` | Researches a related topic; tags results `agent-expanded` | same as search |

`ResearchEnv` gives tools what they need for one run: the source registry (limited to the user's sources), ingestion, the vector store, memory, the model, and per-source totals. It skips (source, query) pairs already searched and URLs already gathered.

`AgentToolRegistry.execute` never raises: a failing tool becomes an error result the agent can react to. Every call is timed, traced (`agent_tool:<name>` span), logged, and kept in `audit_log`.

**Adding tools.** `AgentToolRegistry.default()` adds the tools named in `AGENT_EXTRA_TOOLS` (`package.module:ClassName`, comma-separated) after the five built-in ones. Broken entries are logged once and skipped. Every agent can then choose them: the reasoning prompt lists each registered tool and its description. The loop handles an added tool like a built-in one, except that it won't run it twice with the same params. The example `run_python` tool (`app/agents/contrib/python_exec.py`, off by default) runs a short calculation in a limited subprocess. See [adding-agent-tools.md](adding-agent-tools.md).

## Confidence scoring

`app/agents/evaluator.py`. After each step the evidence gets a score from 0 to 1.

**Signals** (each 0–1), weighted:

| Signal | Weight | Meaning |
|---|---|---|
| relevance | 0.30 | Share of the question's key terms found in the evidence |
| source_diversity | 0.20 | Distinct sources, full at 3 |
| query_diversity | 0.15 | Distinct searches, full at 3 |
| agreement | 0.15 | Verified claims: 0.5 + 0.5 × (supported − contradicted) / checked. Unchecked: 0.5 with 2+ sources, else 0.2 |
| volume | 0.10 | Passages, full at 8 |
| quantitative | 0.05 | The evidence has numbers with units (%, ms, million, …) |
| past_research | 0.05 | Something was recalled from earlier sessions |

Penalties: up to −0.3 for contradicted claims, −0.1 when everything comes from one source.

**Model judgement.** When a model is configured and there is evidence, the model reads the question and the passages most relevant to it (BM25-ranked, so a long evidence list doesn't hide the useful part) and returns a confidence, whether the evidence addresses the question, whether sources agree, contradictions, gaps and key claims. The final score is `0.4 × signals + 0.6 × model`, minus 0.05 per contradiction it names (up to 3) and 0.1 if it says the sources contradict each other, and capped at 0.35 if the evidence doesn't address the question. If the model fails or takes longer than its time limit, the signals alone count.

**Thresholds:** above 0.75 answer; 0.4–0.75 keep researching; at the budget answer anyway, with the limited-evidence note below 0.4.

**Teams.** A specialist's confidence is its own loop's score. The fact-check scores 1 per supported claim, 0.5 per unclear, 0 per contradicted, averaged. The team's confidence is `0.7 × mean(researchers) + 0.3 × fact-check` (researchers alone when there is no fact-check).

## Multi-agent coordination

`app/agents/coordinator.py`, `app/agents/specialists/`, `app/agents/events.py`, `workers/agents.py`.

**Routing.** The model classifies the question (`agent_route`); if it can't, keywords do (`route_by_keywords`):

| Kind | Example wording | Agents |
|---|---|---|
| comparison | "vs", "compare", "trade-offs", "which is better" | Academic + Practitioner, then Fact-check |
| theory | "theorem", "proof", "complexity", "research shows", "why does" | Academic |
| implementation | "how to", "set up", "deploy", "in production", "best practices" | Practitioner |
| simple | anything else | the coordinator's own loop (fastest) |

`AGENT_MULTI_ENABLED=false` makes every question simple. Follow-ups route on the latest question.

**Specialists** are the same ReAct loop with a profile: a focus for the prompt and preferred sources (Academic: arXiv, Wikipedia; Practitioner: Reddit, Hacker News, DuckDuckGo, Stack Overflow). They research only: at most 4 iterations, starting new steps only in the first 40% of `AGENT_SPECIALIST_TIMEOUT_S`, and they report `AgentFindings` (key claims, confidence, sources, gaps, contradictions) and their passages instead of writing an answer.

**Protocol.**

```mermaid
sequenceDiagram
    participant API as API (coordinator)
    participant R as Redis
    participant W as Celery worker (agents queue)
    API->>R: SUBSCRIBE sift:agent-run:<run_id>
    API->>W: send_task run_specialist(run_id, agent, request) ×N
    W->>R: PUBLISH {"kind": "started", "agent"}
    loop each step
        W->>R: PUBLISH {"kind": "event", "agent", "event"}
        R-->>API: relayed to the SSE stream
    end
    W->>R: PUBLISH {"kind": "done", "agent", "outcome" | "error"}
    API->>API: fact-check claims (in-process, ≤3, in parallel)
    API->>API: synthesize with every agent's evidence
```

1. The coordinator subscribes to the run's channel, then queues one `workers.agents.run_specialist` task per specialist on the `agents` queue. The request carries the question, sources, user and seed passages (without embeddings).
2. Each task runs its specialist and publishes `started`, every step as an `event`, then `done` with the outcome (findings, steps, passages, source totals). Tasks never wait on other tasks.
3. Specialists run in parallel. A specialist no worker starts within 8 s runs in the API process instead. If Redis or Celery is down, all of them do (`LocalDispatcher`). A specialist that hasn't finished by its time limit is dropped with "timed out"; one that crashes is dropped with its error. The answer uses whoever reported.
4. The fact-check agent takes the researchers' key claims in turn (Academic's first, Practitioner's first, Academic's second; at most 3) and verifies them in parallel.
5. The coordinator writes the answer from all evidence, with a note listing each agent's claims and the fact-check verdicts, so the answer attributes perspectives and avoids contradicted claims. If no specialist found anything, the coordinator researches the question itself.

## Events and traces

**SSE.** Deep runs add four events to the usual stream, one set per step and agent: `agent_thinking {agent, iteration, reasoning}`, `agent_action {agent, iteration, action, ...params}`, `agent_action_complete {agent, iteration, action, results_count, duration_ms, summary}` and `agent_evaluation {agent, iteration, confidence, gaps, decision}`. `complete` gains `agent` (mode, agents, iterations, confidence, stop reason, tools used) and, for saved runs, `turn_id`. The frontend's types are in `frontend/src/types/agent.ts`.

**Traces.** After a saved Deep run, one `agent_traces` row per agent stores every iteration: reasoning → action (type and params) → result (summary, count, duration, error) → confidence before and after, plus the citation numbers of the sources that step found. `GET /api/v1/sessions/{id}/turns/{turn_id}/trace` returns them (owner and shared viewers; 404 when no agent ran), with the coordinator's routing decision and who was dispatched. `TurnOut.has_trace` tells the frontend whether to show "View agent trace".

## Proactive intelligence

`app/agents/proactive.py`, `app/agents/trending.py`, `workers/scheduled.py`, `app/api/routes/suggestions.py`.

A weekly job (Celery beat, Mondays 06:00 UTC) analyzes the knowledge graph of every user who researched in the last 30 days. It is rule-based, with no model calls, so it is cheap and explainable:

| Kind | Finds | Limit |
|---|---|---|
| `knowledge_gap` | Entities mentioned at least twice but linked to at most one other (people and organizations excluded) | 3 |
| `stale_knowledge` | Technologies, libraries, services and protocols last researched over 30 days ago | 3 |
| `incomplete_comparison` | Two alternatives (or two implementations of the same thing) researched in different sessions and never compared | 3 |
| `trending` | Hacker News front-page stories (and r/programming with Reddit keys) that name an entity the user knows; cached 1 h, skipped if unreachable | 2 |

Each topic appears in one suggestion. Suggestions are kept in `research_suggestions` with a dedupe key, so a second run adds nothing new; a suggestion whose reason is gone expires, and can come back later. The user gets one notification per run that found something new. `POST /suggestions/{id}/execute` streams normal research for the suggested question, names the session after the suggestion, tags it `proactive`, marks the suggestion executed and sends a "Suggested research is ready" notification. `POST /suggestions/refresh` runs the analysis on demand.

## When things fail

| Failure | What happens |
|---|---|
| Model error, quota or slow start | Every call retries once on the fallback model (`LLM_FALLBACK_*`, NVIDIA Nemotron by default). Agent decisions fall back to the fixed policy and signal-only confidence |
| A model call hangs | Cut at 20 s (or the time left); policy or signals take over |
| A source fails | `source_error` event; the agent keeps going with the others |
| A specialist is slow, crashes or no worker starts it | Runs in-process, or is dropped with its error; the answer uses the rest |
| The fact-check fails | Left out; team confidence uses the researchers alone |
| Both models fail on the answer | `error {code: "model_unavailable"}`; a first question's empty session is deleted |

## Performance

Measured on 21 Dec 2026 with `benchmarks/agent_benchmarks.py` against the dev stack:

- models: Gemini 2.5 Flash (free tier), with the NVIDIA fallback;
- sources: 5 live sources;
- runs: 3 of each kind, end to end through the API, as the app runs them.

| Kind | Target | Median total (range) | Median first answer token | Met |
|---|---|---|---|---|
| Simple question, one agent | under 10 s | 26.0 s (18.3–78.2 s) | 16.8 s | No |
| Comparison, team of three | under 30 s | 62.3 s (48.8–63.0 s) | 60.4 s | No |
| Proactive analysis, 100 entities | under 60 s | 0.03 s | — | Yes |

**Simple questions.**
- Each run took one or two steps and finished at 0.52–0.90 confidence.
- **The search step took 7.7 s.** The five sources ran in parallel; arXiv was the slowest at a 5.8 s median, and Stack Overflow the fastest at 0.6 s.
- **About 9 s more passed before the first answer token.** That's two model calls (choosing the step, judging the evidence), plus embedding and retrieval. Writing the answer took another 5–9 s.
- **The 78 s run was the first after a restart.** The embedding model loads on first use.

**Comparisons.**
- **The specialists took 36.8 s.** That's from dispatch until both had reported; each plans, then searches.
- **Model timeouts caused the worst delays.** In 2 of the 6 specialist runs, the main model didn't answer the planning call within 20 s, so the agent gave up on it and followed its fixed policy.
- **The fact-check took 12–19 s after that.** It checks three claims in parallel, with a median of 11.5 s per claim.
- **The answer started a few seconds after the fact-check.**

**Why the targets aren't met.** They assume fast model calls. With free-tier hosted models, each call takes 1.5–4 s, and a third of specialist runs wait out the 20 s fallback timer. Live sources add 4–8 s per search round. Not tried yet, in rough order of likely gain:
1. Skipping the specialists' planning step for short questions.
2. Sharing search results between specialists.
3. A paid model tier.

**Changed since these runs (22 December 2026):** every model call now switches to the fallback model after 8 s. Before, an agent call that hung was cancelled at 20 s, before the fallback had a turn.

To measure again, run this from `backend/`, with a token for a signed-in user:

```bash
python -m benchmarks.agent_benchmarks all --api http://localhost:8000 --token-file token.txt --runs 3 --json results.json
```

## Settings

| Setting | Default | Effect |
|---|---|---|
| `AGENT_MODE_ENABLED` | `true` | Deep research uses agents (off: Deep runs the fixed pipeline) |
| `AGENT_MULTI_ENABLED` | `true` | Comparisons and theory/implementation questions use specialists |
| `AGENT_MAX_ITERATIONS` | `8` | Iteration budget of a single agent |
| `AGENT_TIME_BUDGET_S` | `150` | Time budget of a single agent |
| `AGENT_SPECIALIST_TIMEOUT_S` | `75` | Time limit of each specialist |
| `AGENT_EXTRA_TOOLS` | empty | Extra tools, `module:Class` comma-separated ([guide](adding-agent-tools.md)) |
| `PROACTIVE_TRENDING_ENABLED` | `true` | Trending suggestions (Hacker News, r/programming) |
| `LLM_FALLBACK_PROVIDER`, `LLM_FALLBACK_MODEL`, `LLM_FALLBACK_AFTER_S` | `nvidia`, Nemotron 3.5 Lightning, `8` | Fallback model, and how long the main model gets before it takes over |

## Code map

| Path | What |
|---|---|
| `app/agents/state.py` | `AgentState`, `AgentStep`, `CompletedStep`, `AgentFindings`, `AgentEvent` → SSE |
| `app/agents/react_loop.py` | The loop, the proposal check and the fixed policy |
| `app/agents/tools.py` | `ResearchEnv`, the five tools, `AgentToolRegistry`, `AGENT_EXTRA_TOOLS` loading |
| `app/agents/contrib/python_exec.py` | Example added tool: `run_python` (off by default) |
| `app/agents/evaluator.py` | Confidence signals, model judgement, thresholds |
| `app/agents/coordinator.py` | Routing, dispatchers (Celery, local), team synthesis, traces |
| `app/agents/specialists/` | Academic, Practitioner and Fact-check agents, `AgentDeps` |
| `app/agents/events.py` | Redis relay (`sift:agent-run:<run_id>`) |
| `app/agents/trace.py` | Trace rows, storage, the trace response |
| `app/agents/proactive.py`, `trending.py` | Suggestions |
| `workers/agents.py` | `run_specialist` Celery task |
| `tests/test_agents/` | Unit tests, including the roadmap's named suite (`test_agent_suite.py`) |
| `tests/test_integration/test_agents_e2e.py` | A team run on real Celery, Redis and ChromaDB |
| `benchmarks/agent_benchmarks.py` | Latency benchmarks |
