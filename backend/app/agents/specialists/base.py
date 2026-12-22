"""Running one specialist agent (Sprint 12).

A specialist is a research loop with its own profile (focus and preferred
sources) that only gathers evidence: it does not write an answer. It reports
its steps as ``AgentEvent``s through ``emit`` and returns a
``SpecialistOutcome``: its findings, its steps and the passages it found.
The coordinator runs specialists in Celery workers or in-process
(``app/agents/coordinator.py``); both use ``SpecialistAgent.run``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.agents.base import AgentProfile
from app.agents.evaluator import AgentEvaluator
from app.agents.react_loop import ReActLoop
from app.agents.state import (
    AgentEvent,
    AgentFindings,
    AgentState,
    AgentType,
    CompletedStep,
    VerificationResult,
)
from app.agents.tools import AgentToolRegistry, ResearchEnv
from app.ingestion.chunker import Chunk

logger = logging.getLogger(__name__)

Emit = Callable[[AgentEvent], Awaitable[None]]

#: Events a specialist passes on. Its status events are left out: the
#: coordinator reports the run's phase, once, for every agent.
RELAYED_EVENTS = frozenset(
    {
        "thinking",
        "action",
        "action_complete",
        "evaluation",
        "source_complete",
        "source_error",
    }
)


@dataclass
class AgentDeps:
    """What an agent needs from the research pipeline."""

    source_registry: Any
    ingestion: Any
    vector_store: Any
    retriever: Any
    synthesizer: Any
    query_analyzer: Any = None
    llm: Any = None
    #: The user's cross-session memory (recall); ``None`` when signed out.
    memory: Any = None
    max_results: int = 10
    retrieval_top_k: int = 20


class SpecialistRequest(BaseModel):
    """One specialist's assignment (JSON-safe, for Celery)."""

    session_id: str
    query: str
    context_query: Optional[str] = None
    focus_query: Optional[str] = None
    user_id: Optional[str] = None
    allowed_sources: Optional[list[str]] = None
    max_iterations: int = 4
    time_budget_s: Optional[float] = None
    #: Follow-ups: the session's earlier passages, to start from.
    seed_chunks: list[Chunk] = Field(default_factory=list)


class SpecialistOutcome(BaseModel):
    """What a specialist hands back to the coordinator."""

    agent: AgentType
    findings: AgentFindings
    steps: list[CompletedStep] = Field(default_factory=list)
    #: Passages it found (not the seed passages it was given).
    chunks: list[Chunk] = Field(default_factory=list)
    source_stats: dict[str, dict[str, Any]] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    results_total: int = 0
    duration_ms: int = 0
    tools_used: list[str] = Field(default_factory=list)
    sub_queries: list[str] = Field(default_factory=list)
    expanded_topics: list[str] = Field(default_factory=list)
    verifications: list[VerificationResult] = Field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        """For Celery's JSON results: without the passages' embeddings."""
        return self.model_dump(
            mode="json", exclude={"chunks": {"__all__": {"embedding"}}}
        )


class SpecialistAgent:
    """A research loop with a specialist's profile (CP-4.4.1, CP-4.4.2)."""

    profile: AgentProfile

    @property
    def agent_type(self) -> AgentType:
        return self.profile.agent_type

    async def run(
        self, request: SpecialistRequest, deps: AgentDeps, emit: Emit
    ) -> SpecialistOutcome:
        started = time.perf_counter()
        user_id = UUID(request.user_id) if request.user_id else None
        env = ResearchEnv(
            session_id=request.session_id,
            source_registry=deps.source_registry,
            ingestion=deps.ingestion,
            vector_store=deps.vector_store,
            max_results=deps.max_results,
            allowed_sources=request.allowed_sources,
            memory=deps.memory if user_id is not None else None,
            user_id=user_id,
            llm=deps.llm,
            preferred=self.profile.preferred_sources,
        )
        seeds = list(request.seed_chunks)
        state = AgentState(
            session_id=request.session_id,
            original_query=request.query,
            context_query=request.context_query,
            focus_query=request.focus_query,
            user_id=user_id,
            agent=self.agent_type,
            max_iterations=max(1, request.max_iterations),
            gathered_knowledge=seeds,
            prior_count=len(seeds),
        )
        loop = ReActLoop(
            registry=AgentToolRegistry.default(),
            evaluator=AgentEvaluator(deps.llm, claims_focus=self.profile.extracts),
            retriever=deps.retriever,
            synthesizer=deps.synthesizer,
            llm=deps.llm,
            query_analyzer=deps.query_analyzer,
            profile=self.profile,
            retrieval_top_k=deps.retrieval_top_k,
            time_budget_s=request.time_budget_s,
        )
        async for event in loop.run(state, env, synthesize=False):
            if event.type in RELAYED_EVENTS:
                await emit(event)

        seed_ids = {c.chunk_id for c in seeds}
        return SpecialistOutcome(
            agent=self.agent_type,
            findings=loop.findings(state),
            steps=state.completed_steps,
            chunks=[c for c in state.gathered_knowledge if c.chunk_id not in seed_ids],
            source_stats=env.source_stats,
            errors=env.errors,
            results_total=env.results_total,
            duration_ms=int((time.perf_counter() - started) * 1000),
            tools_used=state.tools_used(),
            sub_queries=state.sub_queries_generated,
            expanded_topics=state.expanded_topics,
            verifications=state.verification_results,
        )


def failed_outcome(
    agent: AgentType, error: str, *, duration_ms: int = 0
) -> SpecialistOutcome:
    """The outcome of a specialist that failed or ran out of time."""
    return SpecialistOutcome(
        agent=agent,
        findings=AgentFindings(agent=agent, error=error, stop_reason=error),
        duration_ms=duration_ms,
    )
