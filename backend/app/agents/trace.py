"""Agent traces: every decision of every agent, stored per answer (Goal 4.5).

``trace_row`` turns an agent's completed steps into an ``agent_traces`` row;
``store_traces`` saves a run's rows; ``load_turn_trace`` reads them back in
the shape ``GET /sessions/{id}/turns/{turn_id}/trace`` returns.

Each iteration links to the answer's citations: the citation ids whose
source URL the step found (``citation_ids``), so the client can highlight
what a step contributed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.state import CompletedStep
from app.db.models import AgentTrace

logger = logging.getLogger(__name__)

#: Agents in the order a trace lists them.
AGENT_ORDER = ("coordinator", "academic", "practitioner", "factcheck")


class TraceAction(BaseModel):
    type: str
    params: dict[str, Any] = Field(default_factory=dict)


class TraceResult(BaseModel):
    summary: str = ""
    results_count: int = 0
    duration_ms: int = 0
    error: Optional[str] = None


class TraceIteration(BaseModel):
    iteration: int
    reasoning: str = ""
    action: TraceAction
    result: TraceResult
    confidence_before: float = 0.0
    confidence_after: float = 0.0
    citation_ids: list[int] = Field(default_factory=list)


class AgentTraceOut(BaseModel):
    agent_type: str
    total_iterations: int
    total_duration_ms: int
    final_confidence: float
    tools_used: list[str] = Field(default_factory=list)
    iterations: list[TraceIteration] = Field(default_factory=list)
    #: Specialists: their findings (key claims, gaps, contradictions).
    findings: Optional[dict[str, Any]] = None
    #: Set when the agent failed or ran out of time.
    error: Optional[str] = None


class DispatchedAgent(BaseModel):
    agent: str
    reason: str


class TurnTraceOut(BaseModel):
    session_id: str
    turn_id: str
    #: single (the coordinator alone) or multi (specialists).
    mode: str = "single"
    #: The kind of question the coordinator saw (simple, comparison, …).
    route: Optional[str] = None
    reasoning: str = ""
    agents_dispatched: list[DispatchedAgent] = Field(default_factory=list)
    traces: list[AgentTraceOut] = Field(default_factory=list)


def _citation_ids(urls: list[str], citations: list[dict[str, Any]]) -> list[int]:
    wanted = set(urls)
    ids: list[int] = []
    for c in citations:
        if c.get("url") and c["url"] in wanted:
            try:
                ids.append(int(c["id"]))
            except (KeyError, TypeError, ValueError):
                continue
    return ids


def trace_iterations(
    steps: list[CompletedStep], citations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The steps as stored: reasoning → action → result → confidence."""
    return [
        TraceIteration(
            iteration=step.iteration + 1,
            reasoning=step.step.reasoning,
            action=TraceAction(type=step.step.action, params=step.step.params),
            result=TraceResult(
                summary=step.summary,
                results_count=step.results_count,
                duration_ms=step.duration_ms,
                error=step.error,
            ),
            confidence_before=round(step.confidence_before, 3),
            confidence_after=round(step.confidence_after, 3),
            citation_ids=_citation_ids(step.source_urls, citations),
        ).model_dump(mode="json")
        for step in steps
    ]


def trace_row(
    *,
    agent_type: str,
    steps: list[CompletedStep],
    duration_ms: int,
    confidence: float,
    tools_used: list[str],
    citations: list[dict[str, Any]],
    details: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """One ``agent_traces`` row's values (without ids)."""
    return {
        "agent_type": agent_type,
        "iterations": trace_iterations(steps, citations),
        "total_iterations": len(steps),
        "total_duration_ms": int(duration_ms),
        "final_confidence": round(float(confidence), 3),
        "tools_used": list(tools_used),
        "details": details or {},
    }


async def store_traces(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    session_id: str,
    turn_id: str,
    rows: list[dict[str, Any]],
) -> int:
    """Save a run's traces (CP-4.5.3); returns how many were saved."""
    if not rows:
        return 0
    async with sessionmaker() as db:
        for row in rows:
            db.add(
                AgentTrace(
                    id=uuid.uuid4(),
                    session_id=UUID(session_id),
                    turn_id=UUID(turn_id),
                    **row,
                )
            )
        await db.commit()
    return len(rows)


async def load_turn_trace(
    db: AsyncSession, *, session_id: UUID, turn_id: UUID
) -> Optional[TurnTraceOut]:
    """A turn's traces, or ``None`` when no agent ran for it."""
    result = await db.execute(
        select(AgentTrace).where(
            AgentTrace.session_id == session_id, AgentTrace.turn_id == turn_id
        )
    )
    rows = list(result.scalars())
    if not rows:
        return None
    rank = {name: i for i, name in enumerate(AGENT_ORDER)}
    rows.sort(key=lambda r: (rank.get(r.agent_type, len(rank)), r.created_at))

    coordinator = next((r for r in rows if r.agent_type == "coordinator"), None)
    details = coordinator.details if coordinator is not None else {}
    traces = [
        AgentTraceOut(
            agent_type=r.agent_type,
            total_iterations=r.total_iterations,
            total_duration_ms=r.total_duration_ms,
            final_confidence=r.final_confidence,
            tools_used=list(r.tools_used or []),
            iterations=[TraceIteration.model_validate(i) for i in r.iterations or []],
            findings=(r.details or {}).get("findings"),
            error=(r.details or {}).get("error"),
        )
        for r in rows
    ]
    return TurnTraceOut(
        session_id=str(session_id),
        turn_id=str(turn_id),
        mode=str(details.get("mode") or "single"),
        route=details.get("route"),
        reasoning=str(details.get("reasoning") or ""),
        agents_dispatched=[
            DispatchedAgent.model_validate(d) for d in details.get("dispatched") or []
        ],
        traces=traces,
    )
