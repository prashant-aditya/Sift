"""The research coordinator: one agent or a team (CP-4.4.4).

For each Deep question the coordinator decides who researches it:

- **simple** (factual or explanatory): it researches the question itself
  with the Sprint 11 loop: the fast single-agent path;
- **comparison** (options, trade-offs, "X vs Y"): the academic and the
  practitioner agents in parallel, then the fact-check agent checks their
  key claims;
- **theory**: the academic agent only;
- **implementation**: the practitioner agent only.

The model decides (``AGENT_ROUTING_*`` prompts); without one, or when its
reply is unusable, keywords do. Specialists run as Celery tasks on the
``agents`` queue and report their steps over Redis (``app/agents/events.py``);
when Celery or Redis is unavailable, or no worker picks a task up, they run
in this process instead. An agent that fails or runs out of time is left
out; if none found anything, the coordinator researches the question itself.
The coordinator then writes one answer from all the evidence, told which
agent found what so it can attribute each perspective.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from typing import Any, Literal, Optional, Protocol

from pydantic import BaseModel, Field

from app.agents.base import COORDINATOR, model_call_timeout
from app.agents.evaluator import INSUFFICIENT_BELOW, AgentEvaluator
from app.agents.events import RedisRelay, Subscription
from app.agents.react_loop import ReActLoop, source_event
from app.agents.specialists import (
    AgentDeps,
    FactCheckAgent,
    SpecialistOutcome,
    SpecialistRequest,
    failed_outcome,
    specialist_for,
)
from app.agents.specialists.factcheck import AGENT_LABELS
from app.agents.state import (
    AgentEvent,
    AgentFindings,
    AgentState,
    AgentStep,
    AgentType,
    CompletedStep,
)
from app.agents.tools import AgentToolRegistry, ResearchEnv, _best_passages
from app.core.prompts import (
    AGENT_INSUFFICIENT_DISCLAIMER,
    AGENT_PERSPECTIVES_NOTE,
    AGENT_ROUTING_SYSTEM_PROMPT,
    AGENT_ROUTING_USER_TEMPLATE,
)
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.observability import annotate, span

logger = logging.getLogger(__name__)

QuestionKind = Literal["simple", "comparison", "theory", "implementation"]

#: Which specialists each kind of question gets ([] = the coordinator alone).
ROUTES: dict[str, list[AgentType]] = {
    "simple": [],
    "comparison": ["academic", "practitioner"],
    "theory": ["academic"],
    "implementation": ["practitioner"],
}

#: Why each agent was chosen (shown in the trace's decision tree).
AGENT_REASONS: dict[str, str] = {
    "coordinator": "A focused question: one general research agent answers it fastest.",
    "academic": "Papers and reference works, for the theory and measured results.",
    "practitioner": "Engineers' experience, for how it behaves in practice.",
    "factcheck": "Checks the most important claims the other agents report.",
}

#: Specialists research a narrower brief, so they get fewer steps.
SPECIALIST_MAX_ITERATIONS = 4
#: Share of a specialist's time limit it may spend starting new steps (a
#: step started just before then still has time to finish).
SPECIALIST_BUDGET_SHARE = 0.4

_COMPARISON = re.compile(
    r"\b(vs\.?|versus|compar\w*|trade-?offs?|differences? between|"
    r"better than|pros and cons|which is better|or should|should (i|we) (use|choose|pick))\b",
    re.IGNORECASE,
)
_IMPLEMENTATION = re.compile(
    r"\b(how (do|can|should|would) (i|we|you)|how to|implement\w*|set ?up|"
    r"configur\w*|deploy\w*|install\w*|migrat\w*|in production|best practices?|"
    r"debug\w*|troubleshoot\w*|tun(e|ing)|benchmark\w*)\b",
    re.IGNORECASE,
)
_THEORY = re.compile(
    r"\b(theor\w*|theorem|proofs?|prove|formal\w*|mathemati\w*|complexity|"
    r"derivation|papers?|research (on|shows?)|studies|state of the art|"
    r"why (does|do|is|are))\b",
    re.IGNORECASE,
)


def route_by_keywords(question: str) -> tuple[QuestionKind, str]:
    """The kind of question from its wording, and why."""
    if _COMPARISON.search(question):
        return "comparison", "It weighs options against each other."
    if _IMPLEMENTATION.search(question):
        return "implementation", "It asks how to build or run something."
    if _THEORY.search(question):
        return "theory", "It asks about theory or what research shows."
    return "simple", "It is a focused question."


class RoutingDecision(BaseModel):
    kind: QuestionKind
    #: Specialists to dispatch; empty means the coordinator alone.
    agents: list[AgentType] = Field(default_factory=list)
    reasoning: str
    decided_by: Literal["model", "keywords"] = "keywords"

    @property
    def mode(self) -> Literal["single", "multi"]:
        return "multi" if self.agents else "single"

    @property
    def dispatched(self) -> list[dict[str, str]]:
        """[{agent, reason}] for the trace's decision tree."""
        agents: list[str] = list(self.agents) or ["coordinator"]
        if len(self.agents) > 1:
            agents.append("factcheck")
        return [{"agent": a, "reason": AGENT_REASONS[a]} for a in agents]


# ---------------------------------------------------------------------------
# Running specialists
# ---------------------------------------------------------------------------

#: ("event", agent, AgentEvent) while agents work; ("outcome", agent,
#: SpecialistOutcome) once per agent.
DispatchItem = tuple[str, AgentType, Any]
Assignment = tuple[AgentType, SpecialistRequest]


class Dispatcher(Protocol):
    def dispatch(
        self, assignments: list[Assignment], *, timeout_s: float
    ) -> AsyncIterator[DispatchItem]: ...


class LocalDispatcher:
    """Runs specialists as tasks in this process."""

    mode = "in-process"

    def __init__(self, deps: AgentDeps) -> None:
        self._deps = deps

    async def run_one(
        self,
        agent: AgentType,
        request: SpecialistRequest,
        queue: asyncio.Queue[DispatchItem],
        timeout_s: float,
    ) -> None:
        started = time.perf_counter()

        async def emit(event: AgentEvent) -> None:
            await queue.put(("event", agent, event))

        try:
            outcome = await asyncio.wait_for(
                specialist_for(agent).run(request, self._deps, emit), timeout_s
            )
        except asyncio.TimeoutError:
            outcome = failed_outcome(agent, "timed out", duration_ms=_ms(started))
        except Exception as exc:
            logger.exception("Specialist %s failed", agent)
            outcome = failed_outcome(
                agent, f"failed ({type(exc).__name__})", duration_ms=_ms(started)
            )
        await queue.put(("outcome", agent, outcome))

    async def dispatch(
        self, assignments: list[Assignment], *, timeout_s: float
    ) -> AsyncIterator[DispatchItem]:
        queue: asyncio.Queue[DispatchItem] = asyncio.Queue()
        tasks = [
            asyncio.create_task(self.run_one(agent, req, queue, timeout_s))
            for agent, req in assignments
        ]
        remaining = len(tasks)
        try:
            while remaining:
                item = await queue.get()
                if item[0] == "outcome":
                    remaining -= 1
                yield item
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()


class CeleryDispatcher:
    """Queues specialists on Celery's ``agents`` queue and relays their
    events from Redis. Agents no worker starts within *start_timeout_s* run
    in this process instead (``fallback``)."""

    mode = "celery"
    task_name = "workers.agents.run_specialist"

    def __init__(
        self,
        celery_app: Any,
        relay: RedisRelay,
        fallback: LocalDispatcher,
        *,
        start_timeout_s: float = 8.0,
        poll_s: float = 0.2,
    ) -> None:
        self._celery = celery_app
        self._relay = relay
        self._fallback = fallback
        self._start_timeout = start_timeout_s
        self._poll = poll_s

    async def dispatch(
        self, assignments: list[Assignment], *, timeout_s: float
    ) -> AsyncIterator[DispatchItem]:
        run_id = uuid.uuid4().hex
        try:
            sub = await self._relay.open(run_id)
        except Exception:
            logger.warning("Agent relay unavailable; running specialists in-process")
            async for item in self._fallback.dispatch(assignments, timeout_s=timeout_s):
                yield item
            return

        try:
            sent: dict[str, Any] = {}
            try:
                for agent, req in assignments:
                    sent[agent] = await asyncio.to_thread(
                        self._celery.send_task,
                        self.task_name,
                        kwargs={
                            "run_id": run_id,
                            "agent_type": agent,
                            "request": req.model_dump(
                                mode="json",
                                exclude={"seed_chunks": {"__all__": {"embedding"}}},
                            ),
                        },
                        queue="agents",
                    )
            except Exception:
                logger.warning("Queueing specialists failed; running them in-process")
                for result in sent.values():
                    await self._revoke(result)
                async for item in self._fallback.dispatch(
                    assignments, timeout_s=timeout_s
                ):
                    yield item
                return

            async for item in self._follow(sub, assignments, sent, timeout_s):
                yield item
        finally:
            try:
                await sub.close()
            except Exception:
                logger.debug("Closing the agent relay failed", exc_info=True)

    async def _follow(
        self,
        sub: Subscription,
        assignments: list[Assignment],
        sent: dict[str, Any],
        timeout_s: float,
    ) -> AsyncIterator[DispatchItem]:
        requests = dict(assignments)
        began = time.monotonic()
        started: set[str] = set()
        moved: set[str] = set()  # now running in-process
        finished: set[str] = set()
        local: asyncio.Queue[DispatchItem] = asyncio.Queue()
        local_tasks: list[asyncio.Task[None]] = []
        try:
            while len(finished) < len(requests):
                while not local.empty():
                    item = local.get_nowait()
                    if item[0] == "outcome":
                        finished.add(item[1])
                    yield item

                message = await sub.get(timeout=self._poll)
                if message is not None:
                    agent = message.get("agent")
                    if (
                        agent in requests
                        and agent not in moved
                        and agent not in finished
                    ):
                        item = self._read(agent, message, started)
                        if item is not None:
                            if item[0] == "outcome":
                                finished.add(agent)
                            yield item

                elapsed = time.monotonic() - began
                for agent, req in requests.items():
                    if agent in finished or agent in moved:
                        continue
                    if agent not in started and elapsed >= self._start_timeout:
                        logger.warning(
                            "No worker started the %s agent; running it in-process",
                            agent,
                        )
                        await self._revoke(sent.get(agent))
                        moved.add(agent)
                        local_tasks.append(
                            asyncio.create_task(
                                self._fallback.run_one(
                                    agent, req, local, max(1.0, timeout_s - elapsed)
                                )
                            )
                        )
                    elif elapsed >= timeout_s + 5:
                        await self._revoke(sent.get(agent))
                        finished.add(agent)
                        yield (
                            "outcome",
                            agent,
                            failed_outcome(
                                agent, "timed out", duration_ms=int(elapsed * 1000)
                            ),
                        )
        finally:
            for task in local_tasks:
                if not task.done():
                    task.cancel()

    @staticmethod
    def _read(
        agent: AgentType, message: dict[str, Any], started: set[str]
    ) -> Optional[DispatchItem]:
        kind = message.get("kind")
        started.add(agent)
        if kind == "event":
            try:
                return ("event", agent, AgentEvent.model_validate(message.get("event")))
            except Exception:
                return None
        if kind == "done":
            if message.get("outcome"):
                try:
                    return (
                        "outcome",
                        agent,
                        SpecialistOutcome.model_validate(message["outcome"]),
                    )
                except Exception:
                    logger.exception("Unreadable outcome from the %s agent", agent)
            return (
                "outcome",
                agent,
                failed_outcome(agent, str(message.get("error") or "failed")),
            )
        return None

    async def _revoke(self, result: Any) -> None:
        if result is None:
            return
        try:
            await asyncio.to_thread(self._celery.control.revoke, result.id)
        except Exception:
            logger.debug("Revoking a specialist task failed", exc_info=True)


# ---------------------------------------------------------------------------
# The coordinator
# ---------------------------------------------------------------------------


class SourceTally:
    """Per-source totals across every agent of a run, for the client's
    source indicators (each agent reports its own running totals)."""

    def __init__(self) -> None:
        self._by_agent: dict[str, dict[str, dict[str, Any]]] = {}

    def update(self, agent: str, name: str, stats: dict[str, Any]) -> None:
        self._by_agent.setdefault(agent, {})[name] = dict(stats)

    def merged(self) -> dict[str, dict[str, Any]]:
        totals: dict[str, dict[str, Any]] = {}
        for per_source in self._by_agent.values():
            for name, st in per_source.items():
                total = totals.setdefault(
                    name, {"results": 0, "latency_ms": 0, "error": None}
                )
                total["results"] += int(st.get("results") or 0)
                total["latency_ms"] = max(
                    total["latency_ms"], int(st.get("latency_ms") or 0)
                )
                if st.get("error") and not total["error"]:
                    total["error"] = st["error"]
        for total in totals.values():
            if total["results"]:
                total["error"] = None
        return totals

    def update_from_event(self, agent: str, event: AgentEvent) -> Optional[str]:
        """Fold a specialist's source event in; returns the source name."""
        name = str(event.data.get("source") or "")
        if not name:
            return None
        if event.type == "source_error":
            self.update(
                agent,
                name,
                {"results": 0, "latency_ms": 0, "error": event.data.get("error")},
            )
        else:
            self.update(
                agent,
                name,
                {
                    "results": event.data.get("results_count") or 0,
                    "latency_ms": event.data.get("latency_ms") or 0,
                    "error": None,
                },
            )
        return name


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


class ResearchCoordinator:
    """Runs one Deep question: routing, research, fact-check, answer.

    Create one per run. After ``run`` finishes, ``relevant`` holds the
    passages behind the answer and ``summary()``, ``audit()`` and
    ``trace_rows()`` describe what happened.
    """

    def __init__(
        self,
        *,
        deps: AgentDeps,
        dispatcher: Optional[Dispatcher] = None,
        max_iterations: int = 8,
        time_budget_s: Optional[float] = None,
        specialist_timeout_s: float = 75.0,
        multi_agent: bool = True,
        registry_factory: Callable[[], AgentToolRegistry] = AgentToolRegistry.default,
    ) -> None:
        self._deps = deps
        self._llm: Optional[_JsonLLM] = deps.llm
        self._dispatcher = dispatcher or LocalDispatcher(deps)
        self._max_iterations = max_iterations
        self._budget = time_budget_s
        self._specialist_timeout = specialist_timeout_s
        self._multi_agent = multi_agent
        self._registry_factory = registry_factory

        self.decision: Optional[RoutingDecision] = None
        self.relevant: list[RetrievedChunk] = []
        self.stop_reason = ""
        self.outcomes: dict[str, SpecialistOutcome] = {}
        self.confidence = 0.0
        self.insufficient = False
        self.tally = SourceTally()
        self.duration_ms = 0
        self._state: Optional[AgentState] = None
        self._env: Optional[ResearchEnv] = None
        self._fell_back = False

    # -- routing ------------------------------------------------------------

    async def route(self, state: AgentState) -> RoutingDecision:
        """Who researches this question (CP-4.4.4)."""
        question = state.original_query
        kind, why = route_by_keywords(state.topic)
        decided_by: Literal["model", "keywords"] = "keywords"
        if self._multi_agent and self._llm is not None:
            judged = await self._route_with_model(state)
            if judged is not None:
                kind, why = judged
                decided_by = "model"
        if not self._multi_agent:
            kind, why = "simple", "Multi-agent research is turned off."
        agents = list(ROUTES[kind])
        if agents:
            names = " and ".join(f"the {AGENT_LABELS[a]} agent" for a in agents)
            plan = f"Handing it to {names}"
            if len(agents) > 1:
                plan += ", then fact-checking their key claims"
            reasoning = f"{why} {plan}."
        else:
            reasoning = f"{why} Researching it directly."
        annotate(route=kind, routed_by=decided_by, question=question[:80])
        return RoutingDecision(
            kind=kind, agents=agents, reasoning=reasoning, decided_by=decided_by
        )

    async def _route_with_model(
        self, state: AgentState
    ) -> Optional[tuple[QuestionKind, str]]:
        assert self._llm is not None
        earlier = ""
        if state.context_query and state.focus_query:
            earlier = state.focus_query
        timeout = model_call_timeout(None)
        with span("agent_route"):
            try:
                data = await asyncio.wait_for(
                    self._llm.generate_json(
                        system=AGENT_ROUTING_SYSTEM_PROMPT,
                        prompt=AGENT_ROUTING_USER_TEMPLATE.format(
                            question=state.original_query[:1000],
                            earlier=earlier[:600] or "none",
                        ),
                        role="agent_route",
                        temperature=0.0,
                        max_tokens=120,
                    ),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                logger.warning(
                    "Routing call took over %.0f s; routing by keywords", timeout
                )
                return None
            except Exception:
                logger.exception("Routing call failed; routing by keywords")
                return None
        if not data:
            return None
        kind = str(data.get("kind") or "").strip().lower()
        if kind not in ROUTES:
            return None
        reason = " ".join(str(data.get("reason") or "").split())[:200]
        if reason and not reason.endswith((".", "!", "?")):
            reason += "."
        return kind, reason or "The model judged the question."  # type: ignore[return-value]

    # -- the run ------------------------------------------------------------

    async def run(
        self, state: AgentState, env: ResearchEnv
    ) -> AsyncGenerator[AgentEvent, None]:
        started = time.perf_counter()
        self._state, self._env = state, env
        self.decision = await self.route(state)
        try:
            if self.decision.mode == "single":
                async for event in self._run_single(state, env):
                    yield event
            else:
                async for event in self._run_team(state, env, self.decision):
                    yield event
        finally:
            self.duration_ms = _ms(started)

    async def _run_single(
        self, state: AgentState, env: ResearchEnv
    ) -> AsyncGenerator[AgentEvent, None]:
        loop = ReActLoop(
            registry=self._registry_factory(),
            evaluator=AgentEvaluator(self._llm),
            retriever=self._deps.retriever,
            synthesizer=self._deps.synthesizer,
            llm=self._llm,
            query_analyzer=self._deps.query_analyzer,
            profile=COORDINATOR,
            retrieval_top_k=self._deps.retrieval_top_k,
            time_budget_s=self._budget,
        )
        async for event in loop.run(state, env):
            if event.type in ("source_complete", "source_error"):
                self.tally.update_from_event("coordinator", event)
            yield event
        self.relevant = loop.relevant
        self.stop_reason = loop.stop_reason
        self.confidence = state.confidence
        self.insufficient = state.insufficient

    async def _run_team(
        self, state: AgentState, env: ResearchEnv, decision: RoutingDecision
    ) -> AsyncGenerator[AgentEvent, None]:
        me: AgentType = "coordinator"
        dispatch_started = time.perf_counter()
        dispatched = [d for d in decision.dispatched]
        step = AgentStep(
            action="dispatch",
            reasoning=decision.reasoning,
            params={"agents": dispatched, "kind": decision.kind},
            agent=me,
        )
        yield AgentEvent(
            type="thinking",
            data={"agent": me, "iteration": 1, "reasoning": decision.reasoning},
        )
        yield AgentEvent(
            type="action",
            data={
                "agent": me,
                "iteration": 1,
                "action": "dispatch",
                "kind": decision.kind,
                "agents": dispatched,
                "sources": env.available_sources(),
            },
        )
        yield AgentEvent(
            type="status",
            data={
                "phase": "searching",
                "sources_active": len(env.available_adapters()),
                "sub_queries_count": 0,
            },
        )

        # 1. The specialists, in parallel.
        request = SpecialistRequest(
            session_id=state.session_id,
            query=state.original_query,
            context_query=state.context_query,
            focus_query=state.focus_query,
            user_id=str(state.user_id) if state.user_id else None,
            allowed_sources=env.allowed_sources or None,
            max_iterations=min(SPECIALIST_MAX_ITERATIONS, state.max_iterations),
            time_budget_s=self._specialist_timeout * SPECIALIST_BUDGET_SHARE,
            seed_chunks=list(state.gathered_knowledge),
        )
        assignments: list[tuple[AgentType, SpecialistRequest]] = [
            (agent, request) for agent in decision.agents
        ]
        with span("agent_dispatch", agents=",".join(decision.agents)):
            async for kind, agent, payload in self._dispatcher.dispatch(
                assignments, timeout_s=self._specialist_timeout
            ):
                if kind == "outcome":
                    self.outcomes[agent] = payload
                    continue
                event: AgentEvent = payload
                if event.type in ("source_complete", "source_error"):
                    name = self.tally.update_from_event(agent, event)
                    if name:
                        yield source_event(name, self.tally.merged()[name])
                    continue
                yield event

        researchers = [self.outcomes[a] for a in decision.agents if a in self.outcomes]
        evidence = _merge_chunks(
            state.gathered_knowledge, *(o.chunks for o in researchers)
        )
        new_passages = len(evidence) - len(state.gathered_knowledge)
        summary = (
            "; ".join(_outcome_line(o) for o in researchers) or "No agent reported"
        )
        done = CompletedStep(
            iteration=0,
            step=step,
            summary=summary,
            results_count=new_passages,
            duration_ms=_ms(dispatch_started),
            confidence_before=0.0,
            confidence_after=0.0,
        )
        state.completed_steps.append(done)
        state.iteration = 1
        yield AgentEvent(
            type="action_complete",
            data={
                "agent": me,
                "iteration": 1,
                "action": "dispatch",
                "results_count": new_passages,
                "duration_ms": done.duration_ms,
                "summary": summary,
            },
        )

        if new_passages <= 0:
            # Nobody found anything: research the question directly.
            self._fell_back = True
            yield AgentEvent(
                type="evaluation",
                data={
                    "agent": me,
                    "iteration": 1,
                    "confidence": 0.0,
                    "gaps": [],
                    "decision": "continue",
                },
            )
            yield AgentEvent(
                type="thinking",
                data={
                    "agent": me,
                    "iteration": 2,
                    "reasoning": "The specialists found no usable evidence, so I'm "
                    "researching the question myself.",
                },
            )
            state.max_iterations = max(state.max_iterations, 1) + 1
            async for event in self._run_single(state, env):
                yield event
            return

        state.gathered_knowledge = evidence

        # 2. The fact-check, when more than one agent researched.
        if len(decision.agents) > 1:
            claims = FactCheckAgent.claims_to_check([o.findings for o in researchers])
            if claims:
                async for event in self._fact_check(claims, state, env):
                    yield event

        # 3. Confidence across the team.
        checked = self.outcomes.get("factcheck")
        self.confidence = _team_confidence(researchers, checked)
        state.confidence = self.confidence
        done.confidence_after = self.confidence
        gaps = _unique([g for o in researchers for g in o.findings.gaps_identified])[:3]
        state.gaps = gaps
        yield AgentEvent(
            type="evaluation",
            data={
                "agent": me,
                "iteration": 1,
                "confidence": self.confidence,
                "gaps": gaps,
                "decision": "synthesize",
            },
        )
        self.stop_reason = (
            "team finished"
            if self.confidence > INSUFFICIENT_BELOW
            else "limited evidence"
        )

        # 4. One answer, attributing each perspective.
        async for event in self._synthesize(state, researchers, checked):
            yield event

    async def _fact_check(
        self,
        claims: list[tuple[AgentType, str]],
        state: AgentState,
        env: ResearchEnv,
    ) -> AsyncGenerator[AgentEvent, None]:
        checker = FactCheckAgent()
        fc_state = AgentState(
            session_id=state.session_id,
            original_query=state.original_query,
            context_query=state.context_query,
            focus_query=state.focus_query,
            user_id=state.user_id,
            agent="factcheck",
            gathered_knowledge=list(state.gathered_knowledge),
        )
        fc_env = ResearchEnv(
            session_id=state.session_id,
            source_registry=self._deps.source_registry,
            ingestion=self._deps.ingestion,
            vector_store=self._deps.vector_store,
            max_results=self._deps.max_results,
            allowed_sources=env.allowed_sources or None,
            llm=self._llm,
        )
        queue: asyncio.Queue[Optional[AgentEvent]] = asyncio.Queue()

        async def emit(event: AgentEvent) -> None:
            await queue.put(event)

        started = time.perf_counter()

        async def work() -> SpecialistOutcome:
            try:
                return await asyncio.wait_for(
                    checker.run(
                        claims,
                        fc_state,
                        fc_env,
                        emit,
                        registry=self._registry_factory(),
                    ),
                    self._specialist_timeout,
                )
            except asyncio.TimeoutError:
                return failed_outcome(
                    "factcheck", "timed out", duration_ms=_ms(started)
                )
            except Exception as exc:
                logger.exception("Fact-check failed")
                return failed_outcome(
                    "factcheck",
                    f"failed ({type(exc).__name__})",
                    duration_ms=_ms(started),
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(work())
        with span("agent_factcheck", claims=len(claims)):
            while True:
                event = await queue.get()
                if event is None:
                    break
                if event.type in ("source_complete", "source_error"):
                    name = self.tally.update_from_event("factcheck", event)
                    if name:
                        yield source_event(name, self.tally.merged()[name])
                    continue
                yield event
        outcome = await task
        self.outcomes["factcheck"] = outcome
        if outcome.chunks:
            state.gathered_knowledge = _merge_chunks(
                state.gathered_knowledge, outcome.chunks
            )
        state.verification_results.extend(outcome.verifications)

    async def _synthesize(
        self,
        state: AgentState,
        researchers: list[SpecialistOutcome],
        checked: Optional[SpecialistOutcome],
    ) -> AsyncGenerator[AgentEvent, None]:
        query = state.context_query or state.original_query
        state.status = "synthesizing"
        yield AgentEvent(type="status", data={"phase": "retrieving"})
        relevant: list[RetrievedChunk] = []
        try:
            relevant = await self._deps.retriever.retrieve(
                query=query,
                session_id=state.session_id,
                chunks=state.gathered_knowledge,
                top_k=self._deps.retrieval_top_k,
            )
        except Exception:
            logger.exception("Coordinator: retrieval failed; ranking by keywords")
            relevant = [
                RetrievedChunk(
                    chunk=c,
                    score=1.0,
                    citation_id=f"{c.source_name}:{c.chunk_id[:8]}",
                )
                for c in _best_passages(
                    query, state.gathered_knowledge, limit=self._deps.retrieval_top_k
                )
            ]
        self.relevant = relevant
        self.insufficient = bool(relevant) and self.confidence < INSUFFICIENT_BELOW
        state.insufficient = self.insufficient
        yield AgentEvent(type="status", data={"phase": "synthesizing"})
        if self.insufficient:
            yield AgentEvent(
                type="token",
                data={
                    "content": AGENT_INSUFFICIENT_DISCLAIMER.format(
                        confidence=self.confidence
                    )
                },
            )
        notes = perspectives_note(researchers, checked)
        with span("synthesize", chunks=len(relevant), team=True):
            async for token in self._deps.synthesizer.synthesize(
                query, relevant, notes=notes
            ):
                yield AgentEvent(type="token", data={"content": token})
        state.status = "complete"

    # -- reporting ----------------------------------------------------------

    @property
    def mode(self) -> str:
        if self.decision is None or self.decision.mode == "single":
            return "single"
        return "multi"

    @property
    def dispatcher_mode(self) -> str:
        return str(getattr(self._dispatcher, "mode", "in-process"))

    def _team(self) -> list[SpecialistOutcome]:
        order = ["academic", "practitioner", "factcheck"]
        return [self.outcomes[a] for a in order if a in self.outcomes]

    @property
    def source_stats(self) -> dict[str, dict[str, Any]]:
        merged = self.tally.merged()
        if self._env is not None:
            for name, st in self._env.source_stats.items():
                merged.setdefault(name, dict(st))
        return merged

    @property
    def errors(self) -> list[str]:
        errors = list(self._env.errors) if self._env is not None else []
        for o in self._team():
            errors += [e for e in o.errors if e not in errors]
        return errors

    @property
    def results_total(self) -> int:
        own = self._env.results_total if self._env is not None else 0
        return own + sum(o.results_total for o in self._team())

    @property
    def expanded_topics(self) -> list[str]:
        topics = list(self._state.expanded_topics) if self._state else []
        for o in self._team():
            topics += [t for t in o.expanded_topics if t not in topics]
        return topics

    def tools_used(self) -> list[str]:
        used: dict[str, None] = {}
        if self._state is not None:
            used.update(dict.fromkeys(self._state.tools_used()))
        for o in self._team():
            used.update(dict.fromkeys(o.tools_used))
        return list(used)

    def total_steps(self) -> int:
        own = self._state.iteration if self._state is not None else 0
        return own + sum(o.findings.iterations for o in self._team())

    def summary(self) -> dict[str, Any]:
        """``complete.agent``: how the run went, for the client."""
        data: dict[str, Any] = {
            "iterations": self.total_steps(),
            "confidence": round(self.confidence, 3),
            "insufficient": self.insufficient,
            "tools_used": self.tools_used(),
            "stop_reason": self.stop_reason,
            "mode": self.mode,
            "agents": [d["agent"] for d in self.dispatched()],
        }
        return data

    def dispatched(self) -> list[dict[str, str]]:
        if self.decision is None:
            return []
        return self.decision.dispatched

    def audit(self) -> dict[str, Any]:
        """What ``metrics.agent`` keeps with the turn."""
        base = self._state.audit() if self._state is not None else {}
        base |= {
            "stop_reason": self.stop_reason,
            "mode": self.mode,
            "route": self.decision.kind if self.decision else None,
            "routed_by": self.decision.decided_by if self.decision else None,
            "dispatcher": self.dispatcher_mode if self.mode == "multi" else None,
            "confidence": round(self.confidence, 3),
        }
        if self._fell_back:
            base["fell_back"] = True
        if self.outcomes:
            base["team"] = {
                o.agent: o.findings.model_dump()
                | {"duration_ms": o.duration_ms, "steps": len(o.steps)}
                for o in self._team()
            }
        return base

    def trace_rows(self, citations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One stored trace per agent that ran (CP-4.5.3)."""
        from app.agents.trace import trace_row

        rows: list[dict[str, Any]] = []
        if self._state is not None:
            details: dict[str, Any] = {
                "mode": self.mode,
                "route": self.decision.kind if self.decision else None,
                "routed_by": self.decision.decided_by if self.decision else None,
                "reasoning": self.decision.reasoning if self.decision else "",
                "dispatched": self.dispatched(),
                "stop_reason": self.stop_reason,
            }
            if self._fell_back:
                details["fell_back"] = True
            rows.append(
                trace_row(
                    agent_type="coordinator",
                    steps=self._state.completed_steps,
                    duration_ms=self.duration_ms,
                    confidence=self.confidence,
                    tools_used=self._state.tools_used(),
                    citations=citations,
                    details=details,
                )
            )
        for o in self._team():
            rows.append(
                trace_row(
                    agent_type=o.agent,
                    steps=o.steps,
                    duration_ms=o.duration_ms,
                    confidence=o.findings.confidence,
                    tools_used=o.tools_used,
                    citations=citations,
                    details={
                        "findings": o.findings.model_dump(),
                        "error": o.findings.error,
                        "stop_reason": o.findings.stop_reason,
                    },
                )
            )
        return rows


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(i for i in items if i))


def _merge_chunks(*groups: list[Chunk]) -> list[Chunk]:
    seen: set[str] = set()
    merged: list[Chunk] = []
    for group in groups:
        for chunk in group:
            if chunk.chunk_id not in seen:
                seen.add(chunk.chunk_id)
                merged.append(chunk)
    return merged


def _outcome_line(outcome: SpecialistOutcome) -> str:
    label = AGENT_LABELS.get(outcome.agent, outcome.agent).capitalize()
    f = outcome.findings
    if f.error:
        return f"{label}: {f.error}"
    return (
        f"{label}: {len(outcome.chunks)} passages, {len(f.key_claims)} key claims, "
        f"{f.confidence:.0%} confident"
    )


def _team_confidence(
    researchers: list[SpecialistOutcome], checked: Optional[SpecialistOutcome]
) -> float:
    """The researchers' average confidence (agents that found evidence),
    weighed with the fact-check's share of supported claims."""
    scores = [o.findings.confidence for o in researchers if o.chunks]
    base = sum(scores) / len(scores) if scores else 0.0
    if checked is not None and not checked.findings.error and checked.steps:
        base = 0.7 * base + 0.3 * checked.findings.confidence
    return round(max(0.0, min(1.0, base)), 3)


def perspectives_note(
    researchers: list[SpecialistOutcome], checked: Optional[SpecialistOutcome]
) -> str:
    """What each agent found, for the answer to attribute perspectives."""
    lines: list[str] = []
    for o in researchers:
        f: AgentFindings = o.findings
        if f.error or not f.key_claims:
            continue
        label = AGENT_LABELS.get(o.agent, o.agent).capitalize()
        sources = ", ".join(f.sources_used[:4]) or "no sources"
        lines.append(f"- {label} agent ({sources}): " + " | ".join(f.key_claims))
    if checked is not None:
        for v in checked.verifications:
            note = f" ({v.note})" if v.note else ""
            lines.append(f'- Fact-check: "{v.claim[:160]}" was {v.verdict}{note}')
    if not lines:
        return ""
    return AGENT_PERSPECTIVES_NOTE.format(findings="\n".join(lines))


__all__ = [
    "AGENT_REASONS",
    "CeleryDispatcher",
    "LocalDispatcher",
    "ResearchCoordinator",
    "ROUTES",
    "RoutingDecision",
    "SourceTally",
    "perspectives_note",
    "route_by_keywords",
]
