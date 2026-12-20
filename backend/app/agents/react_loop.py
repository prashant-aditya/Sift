"""Reason → Act → Observe → Evaluate (CP-4.1.3 – CP-4.1.5).

Each iteration the agent:

1. **Reasons**: an LLM call sees the question, the actions it can take, a
   summary of what it has done and found, and the iterations left, and picks
   one action (CP-4.1.4).  The choice is checked; an invalid or failed choice
   falls back to a fixed policy, so a flaky model can't stall the run.
2. **Acts**: decompose runs the query analyzer; every other action runs a
   registered tool.
3. **Observes**: the result is folded into ``AgentState``.
4. **Evaluates**: ``AgentEvaluator`` scores the evidence; above the threshold
   the agent answers.

The loop always ends in synthesis: when confidence is high, when the agent
judges the question answered, when ``max_iterations`` is reached, or when the
time budget runs out (CP-4.1.5).  Each stage yields ``AgentEvent``s for SSE.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any, Optional, Protocol

from app.agents.base import COORDINATOR, AgentProfile
from app.agents.evaluator import INSUFFICIENT_BELOW, AgentEvaluator, Evaluation
from app.agents.state import (
    TOOL_ACTIONS,
    AgentEvent,
    AgentState,
    AgentStep,
    CompletedStep,
)
from app.agents.tools import (
    AgentToolRegistry,
    ResearchEnv,
    ToolResult,
    _best_passages,
    broader_query,
)
from app.core.prompts import (
    AGENT_INSUFFICIENT_DISCLAIMER,
    AGENT_REASONING_SYSTEM_PROMPT,
    AGENT_REASONING_USER_TEMPLATE,
    AGENT_TOOL_DESCRIPTIONS,
)
from app.db.vector_store import RetrievedChunk
from app.observability import annotate, span
from app.sources.text import search_phrase

logger = logging.getLogger(__name__)

#: Words in a model-written gap that describe the evidence, not the topic.
_GAP_FILLER = frozenset(
    """evidence provided information detail details specific specifics missing
    mention mentions mentioned source sources question user compare comparison
    describes described explain explains explanation lacks lack unclear whether
    passage passages cover covers covered discuss discusses""".split()
)


def gap_query(gap: str, *, max_terms: int = 4) -> str:
    """Search keywords for a gap: its topic words, without filler such as
    "The evidence does not compare"."""
    text = gap.removeprefix("No evidence yet about ").strip()
    words = [w for w in text.split() if w.strip(".,;:()\"'").lower() not in _GAP_FILLER]
    return search_phrase(" ".join(words), max_terms=max_terms)


ACTIONS = ("decompose", "search", "refine", "verify", "expand", "recall", "synthesize")
#: Actions that search sources (the client shows source progress for them).
SEARCH_ACTIONS = ("search", "refine", "verify", "expand")


class _JsonLLM(Protocol):
    async def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = ...,
        max_tokens: int = ...,
    ) -> Optional[dict[str, Any]]: ...


class _Analyzer(Protocol):
    async def decompose(self, query: str) -> list[str]: ...


class ReActLoop:
    """One agent's research run. Create one per run: it keeps the final
    evidence in ``relevant`` for the caller's citations."""

    def __init__(
        self,
        *,
        registry: AgentToolRegistry,
        evaluator: AgentEvaluator,
        retriever: Any,
        synthesizer: Any,
        llm: Optional[_JsonLLM] = None,
        query_analyzer: Optional[_Analyzer] = None,
        profile: AgentProfile = COORDINATOR,
        retrieval_top_k: int = 20,
        time_budget_s: Optional[float] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._registry = registry
        self._evaluator = evaluator
        self._retriever = retriever
        self._synthesizer = synthesizer
        self._llm = llm
        self._analyzer = query_analyzer
        self._profile = profile
        self._top_k = retrieval_top_k
        self._budget = time_budget_s
        self._clock = clock
        self.relevant: list[RetrievedChunk] = []
        #: Why the loop stopped researching.
        self.stop_reason = ""

    # ------------------------------------------------------------------
    # The loop
    # ------------------------------------------------------------------

    async def run(
        self, state: AgentState, env: ResearchEnv
    ) -> AsyncGenerator[AgentEvent, None]:
        agent = self._profile.agent_type
        state.agent = agent
        deadline = self._clock() + self._budget if self._budget else None

        while not state.is_terminal and state.iteration < state.max_iterations:
            if (
                deadline is not None
                and self._clock() >= deadline
                and state.gathered_knowledge
            ):
                self.stop_reason = "time budget reached"
                break

            state.status = "thinking"
            step = await self._reason(state, env)
            yield AgentEvent(
                type="thinking",
                data={
                    "agent": agent,
                    "iteration": state.iteration + 1,
                    "reasoning": step.reasoning,
                },
            )

            if step.action == "synthesize":
                state.completed_steps.append(
                    CompletedStep(
                        iteration=state.iteration,
                        step=step,
                        summary="The evidence answers the question; writing the answer",
                        confidence_before=state.confidence,
                        confidence_after=state.confidence,
                    )
                )
                state.iteration += 1
                self.stop_reason = "agent chose to answer"
                break

            yield AgentEvent(type="action", data=self._action_data(step, state, env))
            before = state.confidence
            started = time.perf_counter()

            if step.action == "decompose":
                result = await self._decompose(state)
                yield AgentEvent(
                    type="status",
                    data={
                        "phase": "decomposed",
                        "sub_queries": state.sub_queries_generated,
                    },
                )
            else:
                state.status = "verifying" if step.action == "verify" else "searching"
                if step.action in SEARCH_ACTIONS:
                    yield AgentEvent(
                        type="status",
                        data={
                            "phase": "searching",
                            "sources_active": len(env.available_adapters()),
                            "sub_queries_count": len(state.sub_queries_generated) or 1,
                        },
                    )
                result = await self._registry.execute(
                    step.action, step.params, state, env
                )

            duration_ms = int((time.perf_counter() - started) * 1000)
            done = self._observe(
                state, step, result, duration_ms=duration_ms, before=before
            )
            for name in result.source_stats:
                yield _source_event(
                    name, env.source_stats.get(name) or result.source_stats[name]
                )
            yield AgentEvent(
                type="action_complete",
                data={
                    "agent": agent,
                    "iteration": state.iteration + 1,
                    "action": step.action,
                    "results_count": result.results_count,
                    "duration_ms": duration_ms,
                    "summary": result.summary,
                },
            )

            last = state.iteration + 1 >= state.max_iterations
            evaluation = await self._evaluate(state, last_iteration=last)
            state.confidence = evaluation.confidence
            state.gaps = evaluation.gaps
            done.confidence_after = evaluation.confidence
            yield AgentEvent(
                type="evaluation",
                data={
                    "agent": agent,
                    "iteration": state.iteration + 1,
                    "confidence": evaluation.confidence,
                    "gaps": evaluation.gaps,
                    "decision": evaluation.decision,
                },
            )
            state.iteration += 1
            if evaluation.decision == "synthesize":
                self.stop_reason = (
                    "confident enough"
                    if evaluation.confidence > 0.75
                    else "iteration budget reached"
                )
                break
        else:
            if not self.stop_reason:
                self.stop_reason = "iteration budget reached"

        annotate(
            agent=agent,
            iterations=state.iteration,
            confidence=state.confidence,
            stop_reason=self.stop_reason,
        )
        async for event in self._synthesize(state):
            yield event

    # ------------------------------------------------------------------
    # Reason
    # ------------------------------------------------------------------

    async def _reason(self, state: AgentState, env: ResearchEnv) -> AgentStep:
        proposed: Optional[AgentStep] = None
        if self._llm is not None:
            proposed = await self._ask_model(state, env)
        step, override = self._check(proposed, state, env)
        if override:
            logger.info(
                "agent_reason session=%s iteration=%d proposed=%s used=%s (%s)",
                state.session_id,
                state.iteration + 1,
                proposed.action if proposed else None,
                step.action,
                override,
            )
        return step

    async def _ask_model(
        self, state: AgentState, env: ResearchEnv
    ) -> Optional[AgentStep]:
        assert self._llm is not None
        tool_lines = [
            f"- {name}: {desc}"
            for name, desc in AGENT_TOOL_DESCRIPTIONS.items()
            if name == "decompose"
        ]
        tool_lines.append(self._registry.get_tool_descriptions())
        tool_lines += [
            f"- {name}: {desc}"
            for name, desc in AGENT_TOOL_DESCRIPTIONS.items()
            if name == "synthesize"
        ]
        system = AGENT_REASONING_SYSTEM_PROMPT.format(
            focus=self._profile.focus,
            actions="\n".join(tool_lines),
            action_names=", ".join(ACTIONS),
        )
        prompt = AGENT_REASONING_USER_TEMPLATE.format(
            query=state.question_for_model(),
            sources=", ".join(env.available_sources()) or "none",
            state=state.summary(),
        )
        with span("agent_reason", iteration=state.iteration + 1):
            try:
                data = await self._llm.generate_json(
                    system=system,
                    prompt=prompt,
                    role="agent_reason",
                    temperature=0.2,
                    max_tokens=500,
                )
            except Exception:
                logger.exception("Agent: reasoning call failed; using the fixed policy")
                return None
        if not data:
            return None
        action = str(data.get("action") or "").strip().lower()
        if action not in ACTIONS:
            return None
        params = data.get("params") if isinstance(data.get("params"), dict) else {}
        reasoning = str(data.get("reasoning") or "").strip()[:600]
        return AgentStep(
            action=action,
            reasoning=reasoning,
            params=params,
            agent=self._profile.agent_type,
        )  # type: ignore[arg-type]

    def _check(
        self, step: Optional[AgentStep], state: AgentState, env: ResearchEnv
    ) -> tuple[AgentStep, str]:
        """The step to run, and why the proposal was replaced (``""`` when
        it wasn't)."""
        if step is None:
            return self._policy(state, env), "no usable proposal" if self._llm else ""

        done = {s.step.action for s in state.completed_steps}
        reason = ""
        if step.action == "decompose" and state.sub_queries_generated:
            reason = "already decomposed"
        elif step.action == "recall" and (env.memory is None or env.user_id is None):
            reason = "no past research (signed out)"
        elif step.action == "recall" and "recall" in done:
            reason = "already recalled"
        elif step.action == "synthesize":
            if not state.gathered_knowledge and state.iterations_left > 1:
                reason = "no evidence yet"
            elif state.confidence < INSUFFICIENT_BELOW and state.iterations_left > 1:
                reason = "confidence too low to stop"
        elif (
            step.action == "verify" and not str(step.params.get("claim") or "").strip()
        ):
            reason = "no claim to verify"
        elif (
            step.action == "expand" and not str(step.params.get("topic") or "").strip()
        ):
            reason = "no topic to expand into"
        elif step.action in ("search", "refine", "expand", "verify"):
            if self._all_searched(step, state, env):
                reason = "already searched"

        if not reason:
            if not step.reasoning:
                step.reasoning = _DEFAULT_REASONING.get(step.action, "")
            return step, ""
        fallback = self._policy(state, env)
        return fallback, reason

    @staticmethod
    def _all_searched(step: AgentStep, state: AgentState, env: ResearchEnv) -> bool:
        params = step.params
        if step.action == "search":
            queries = params.get("queries") or params.get("query")
            if isinstance(queries, str):
                queries = [queries]
            if not queries:
                return False
        elif step.action == "refine":
            new_query = str(params.get("new_query") or "").strip()
            if not new_query:
                return False
            queries = [new_query]
        elif step.action == "expand":
            queries = [str(params.get("topic") or "")]
        else:  # verify
            queries = [search_phrase(str(params.get("claim") or ""), max_terms=4)]
        names = params.get("sources") or env.available_sources()
        if isinstance(names, str):
            names = [names]
        return all(
            state.searched_with(str(n).lower(), str(q))
            for n in names
            for q in queries
            if str(q).strip()
        )

    def _policy(self, state: AgentState, env: ResearchEnv) -> AgentStep:
        """The fixed strategy: decompose, search every sub-question, refine
        when little came back, recall past research, follow gaps, answer."""
        agent = self._profile.agent_type
        done = {s.step.action for s in state.completed_steps}
        searched = set(state.unique_queries())

        def step(action: str, reasoning: str, **params: Any) -> AgentStep:
            return AgentStep(
                action=action, reasoning=reasoning, params=params, agent=agent
            )  # type: ignore[arg-type]

        if (
            not state.sub_queries_generated
            and not state.sources_searched
            and self._analyzer is not None
        ):
            return step(
                "decompose", "Breaking the question into focused sub-questions first."
            )
        pending = [
            q for q in state.sub_queries_generated if q.strip().lower() not in searched
        ]
        if pending:
            return step(
                "search",
                "Searching the sub-questions that haven't been covered yet.",
                queries=pending[:4],
            )
        if not state.sources_searched:
            return step(
                "search",
                "Searching for the question directly.",
                queries=[state.topic],
            )
        if len(state.gathered_knowledge) < 3 and "refine" not in done:
            new_query = broader_query(state.topic)
            if new_query.lower() not in searched:
                return step(
                    "refine",
                    "The searches found very little; trying shorter keywords.",
                    failed_query=state.topic,
                    new_query=new_query,
                )
        if env.memory is not None and env.user_id is not None and "recall" not in done:
            return step(
                "recall",
                "Checking past research for anything relevant.",
                query=state.topic,
            )
        for gap in state.gaps:
            # Gaps are keywords ("No evidence yet about x") or, from the
            # model, whole sentences: search their key terms.
            topic = gap_query(gap)
            if topic and topic.lower() not in searched:
                return step("search", f'Filling a gap: "{gap[:120]}".', queries=[topic])
        return step(
            "synthesize", "The evidence covers the question; writing the answer."
        )

    # ------------------------------------------------------------------
    # Act / observe / evaluate
    # ------------------------------------------------------------------

    async def _decompose(self, state: AgentState) -> ToolResult:
        sub: list[str] = []
        if self._analyzer is not None:
            try:
                # Follow-ups: the question with its context, as the fixed
                # pipeline does.
                sub = await self._analyzer.decompose(
                    state.context_query or state.original_query
                )
            except Exception:
                logger.exception(
                    "Agent: decomposition failed; searching the question as asked"
                )
        sub = list(dict.fromkeys(q.strip() for q in sub if q and q.strip())) or [
            state.topic
        ]
        state.sub_queries_generated = sub
        state.current_plan = [
            AgentStep(action="search", params={"queries": [q]}, agent=state.agent)
            for q in sub
        ]
        shown = "; ".join(sub[:4]) + ("…" if len(sub) > 4 else "")
        return ToolResult(
            summary=f"Split into {len(sub)} sub-questions: {shown}",
            results_count=len(sub),
        )

    def _observe(
        self,
        state: AgentState,
        step: AgentStep,
        result: ToolResult,
        *,
        duration_ms: int,
        before: float,
    ) -> CompletedStep:
        known = {c.chunk_id for c in state.gathered_knowledge}
        state.gathered_knowledge.extend(
            c for c in result.chunks if c.chunk_id not in known
        )
        for source, query in result.searched:
            state.record_search(source, query)
        if result.verification is not None:
            state.verification_results.append(result.verification)
        state.recalled_count += result.recalled
        if step.action == "expand":
            topic = str(step.params.get("topic") or "").strip()
            if topic and topic not in state.expanded_topics:
                state.expanded_topics.append(topic)
        # The plan is what's left of the sub-questions.
        searched = set(state.unique_queries())
        state.current_plan = [
            p
            for p in state.current_plan
            if not any(q.lower() in searched for q in p.params.get("queries", []))
        ]
        done = CompletedStep(
            iteration=state.iteration,
            step=step,
            summary=result.summary,
            results_count=result.results_count,
            duration_ms=duration_ms,
            confidence_before=before,
            confidence_after=before,
            source_urls=result.source_urls,
            error=result.error,
            tags=result.tags,
        )
        state.completed_steps.append(done)
        return done

    async def _evaluate(self, state: AgentState, *, last_iteration: bool) -> Evaluation:
        with span("agent_evaluate", iteration=state.iteration + 1) as ev:
            evaluation = await self._evaluator.evaluate(
                state, last_iteration=last_iteration
            )
            ev.set_attr(
                confidence=evaluation.confidence,
                heuristic=evaluation.heuristic,
                decision=evaluation.decision,
            )
        return evaluation

    # ------------------------------------------------------------------
    # Synthesize
    # ------------------------------------------------------------------

    async def _synthesize(self, state: AgentState) -> AsyncGenerator[AgentEvent, None]:
        state.status = "synthesizing"
        query = state.context_query or state.original_query
        yield AgentEvent(type="status", data={"phase": "retrieving"})
        relevant: list[RetrievedChunk] = []
        if state.gathered_knowledge:
            try:
                relevant = await self._retriever.retrieve(
                    query=query,
                    session_id=state.session_id,
                    chunks=state.gathered_knowledge,
                    top_k=self._top_k,
                )
            except Exception:
                logger.exception(
                    "Agent: retrieval failed; ranking passages by keywords"
                )
                relevant = [
                    RetrievedChunk(
                        chunk=c,
                        score=1.0,
                        citation_id=f"{c.source_name}:{c.chunk_id[:8]}",
                    )
                    for c in _best_passages(
                        query, state.gathered_knowledge, limit=self._top_k
                    )
                ]
        self.relevant = relevant

        state.insufficient = bool(relevant) and state.confidence < INSUFFICIENT_BELOW
        yield AgentEvent(type="status", data={"phase": "synthesizing"})
        if state.insufficient:
            yield AgentEvent(
                type="token",
                data={
                    "content": AGENT_INSUFFICIENT_DISCLAIMER.format(
                        confidence=state.confidence
                    )
                },
            )
        with span("synthesize", chunks=len(relevant)):
            async for token in self._synthesizer.synthesize(query, relevant):
                yield AgentEvent(type="token", data={"content": token})
        state.status = "complete"

    # ------------------------------------------------------------------

    def _action_data(
        self, step: AgentStep, state: AgentState, env: ResearchEnv
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "agent": self._profile.agent_type,
            "iteration": state.iteration + 1,
            "action": step.action,
        }
        p = step.params
        if step.action in SEARCH_ACTIONS:
            requested = p.get("sources")
            names = [
                a.name
                for a in env.pick(requested if isinstance(requested, list) else None)
            ]
            data["sources"] = names
        if step.action == "search":
            q = p.get("queries") or p.get("query")
            data["queries"] = ([q] if isinstance(q, str) else list(q or [])) or (
                [
                    x
                    for x in state.sub_queries_generated
                    if x.lower() not in set(state.unique_queries())
                ][:4]
                or [state.topic]
            )
        elif step.action == "refine":
            data["queries"] = [
                str(
                    p.get("new_query")
                    or broader_query(str(p.get("failed_query") or state.topic))
                )
            ]
        elif step.action == "expand":
            data["topic"] = str(p.get("topic") or "")
            data["queries"] = [data["topic"]]
        elif step.action == "verify":
            data["claim"] = str(p.get("claim") or "")
        elif step.action == "recall":
            data["queries"] = [str(p.get("query") or state.topic)]
        return data


_DEFAULT_REASONING = {
    "decompose": "Breaking the question into focused sub-questions.",
    "search": "Searching for evidence.",
    "refine": "Rewording a search that found little.",
    "verify": "Checking an important claim against primary sources.",
    "recall": "Looking for relevant past research.",
    "expand": "Researching a closely related topic.",
    "synthesize": "The evidence answers the question; writing the answer.",
}


def _source_event(name: str, stats: dict[str, Any]) -> AgentEvent:
    """Running totals for one source, as the client's source indicators
    expect (one terminal event per source; later ones replace it)."""
    if not stats.get("results") and stats.get("error"):
        return AgentEvent(
            type="source_error", data={"source": name, "error": stats["error"]}
        )
    return AgentEvent(
        type="source_complete",
        data={
            "source": name,
            "results_count": int(stats.get("results") or 0),
            "latency_ms": int(stats.get("latency_ms") or 0),
        },
    )


__all__ = ["ReActLoop", "ACTIONS", "SEARCH_ACTIONS", "TOOL_ACTIONS"]
