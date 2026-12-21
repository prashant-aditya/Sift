"""What a research agent knows and has done (CP-4.1.1, CP-4.1.2, CP-4.4.5).

``AgentState`` is plain data: the loop updates it, tools read it, and it
serializes to JSON for the audit trail stored with each turn.
``AgentEvent`` is what the loop reports while it works; the orchestrator
turns each one into an SSE event (``agent_thinking``, ``agent_action``,
``agent_action_complete``, ``agent_evaluation``, ``token``).
"""

from __future__ import annotations

import json
from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.ingestion.chunker import Chunk

AgentType = Literal["coordinator", "academic", "practitioner", "factcheck"]

AgentStatus = Literal[
    "thinking", "searching", "verifying", "synthesizing", "complete", "stuck"
]

ActionType = Literal[
    "decompose",
    "search",
    "refine",
    "verify",
    "expand",
    "recall",
    "synthesize",
    # The coordinator handing the question to specialist agents (Sprint 12).
    "dispatch",
]

#: Actions that run a registered tool (decompose and synthesize are handled
#: by the loop itself).
TOOL_ACTIONS: tuple[str, ...] = ("search", "refine", "verify", "expand", "recall")

#: Tag on knowledge gathered by the expand tool (CP-4.2.6), also added to
#: the session's tags.
AGENT_EXPANDED_TAG = "agent-expanded"


class AgentStep(BaseModel):
    """One planned action: what the agent decided to do and why."""

    #: One of ActionType, or the name of a tool added with
    #: AGENT_EXTRA_TOOLS (docs/adding-agent-tools.md).
    action: str
    reasoning: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    agent: AgentType = "coordinator"


class CompletedStep(BaseModel):
    """An executed step, as kept in the audit trail."""

    iteration: int
    step: AgentStep
    summary: str
    results_count: int = 0
    duration_ms: int = 0
    confidence_before: float = 0.0
    confidence_after: float = 0.0
    #: URLs of the evidence this step added (maps steps to citations later).
    source_urls: list[str] = Field(default_factory=list)
    error: Optional[str] = None
    tags: list[str] = Field(default_factory=list)


class AgentFindings(BaseModel):
    """What one specialist reports back to the coordinator (CP-4.4.5)."""

    agent: AgentType
    #: The most important claims its evidence supports (at most 3).
    key_claims: list[str] = Field(default_factory=list)
    confidence: float = 0.0
    #: Sources that returned evidence for this agent.
    sources_used: list[str] = Field(default_factory=list)
    contradictions_found: list[str] = Field(default_factory=list)
    gaps_identified: list[str] = Field(default_factory=list)
    iterations: int = 0
    stop_reason: str = ""
    #: Set when the agent failed or ran out of time.
    error: Optional[str] = None


class VerificationResult(BaseModel):
    """The verify tool's verdict on one claim."""

    claim: str
    verdict: Literal["supported", "contradicted", "unclear"] = "unclear"
    note: str = ""
    evidence_urls: list[str] = Field(default_factory=list)


class AgentState(BaseModel):
    """Everything one research agent knows during a run."""

    session_id: str
    original_query: str
    #: The question with earlier-turn context, for follow-ups; synthesis
    #: answers this; planning and searching use ``topic`` (below).
    context_query: Optional[str] = None
    #: For follow-ups: the earlier question(s) and the follow-up, short
    #: enough to search with and to judge relevance by.
    focus_query: Optional[str] = None
    user_id: Optional[UUID] = None
    agent: AgentType = "coordinator"

    current_plan: list[AgentStep] = Field(default_factory=list)
    completed_steps: list[CompletedStep] = Field(default_factory=list)
    gathered_knowledge: list[Chunk] = Field(default_factory=list)
    sub_queries_generated: list[str] = Field(default_factory=list)
    #: source name -> queries already sent to it
    sources_searched: dict[str, list[str]] = Field(default_factory=dict)
    verification_results: list[VerificationResult] = Field(default_factory=list)
    #: Passages recalled from the user's earlier sessions.
    recalled_count: int = 0
    #: Follow-ups: passages from earlier turns of the session, given to the
    #: agent before its first step.
    prior_count: int = 0
    expanded_topics: list[str] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)

    iteration: int = 0
    max_iterations: int = 8
    confidence: float = 0.0
    status: AgentStatus = "thinking"
    #: Set when the answer comes from too little evidence (CP-4.3.3).
    insufficient: bool = False

    @property
    def is_terminal(self) -> bool:
        return self.status in ("complete", "stuck")

    @property
    def iterations_left(self) -> int:
        return max(0, self.max_iterations - self.iteration)

    @property
    def topic(self) -> str:
        """What to search for and judge relevance against: the follow-up
        with its earlier questions, or the question itself."""
        return self.focus_query or self.original_query

    def question_for_model(self, limit: int = 3000) -> str:
        """The question as a model should read it: with the earlier
        conversation for follow-ups (its end, when long)."""
        text = self.context_query or self.original_query
        return text if len(text) <= limit else "…" + text[-limit:]

    def unique_queries(self) -> list[str]:
        """Every distinct query searched so far, in first-seen order."""
        seen: dict[str, None] = {}
        for queries in self.sources_searched.values():
            for q in queries:
                seen.setdefault(q.strip().lower(), None)
        return list(seen)

    def searched_with(self, source: str, query: str) -> bool:
        q = query.strip().lower()
        return any(
            q == s.strip().lower() for s in self.sources_searched.get(source, [])
        )

    def record_search(self, source: str, query: str) -> None:
        if not self.searched_with(source, query):
            self.sources_searched.setdefault(source, []).append(query)

    def known_urls(self) -> set[str]:
        return {c.source_url for c in self.gathered_knowledge if c.source_url}

    def source_names(self) -> set[str]:
        return {c.source_name for c in self.gathered_knowledge if c.source_name}

    def tools_used(self) -> list[str]:
        used: dict[str, None] = {}
        for done in self.completed_steps:
            used.setdefault(done.step.action, None)
        return list(used)

    def summary(self, *, max_titles: int = 12) -> str:
        """A compact description of the state for the reasoning prompt."""
        lines = [
            f"Iteration: {self.iteration + 1} of {self.max_iterations} "
            f"({self.iterations_left} left, including this one)",
            f"Confidence so far: {self.confidence:.2f}",
        ]
        if self.sub_queries_generated:
            lines.append("Sub-questions: " + "; ".join(self.sub_queries_generated[:8]))
        if self.sources_searched:
            lines.append("Searched:")
            for source, queries in self.sources_searched.items():
                shown = "; ".join(f'"{q}"' for q in queries[:6])
                lines.append(f"  - {source}: {shown}")
        else:
            lines.append("Searched: nothing yet")
        lines.append(
            f"Evidence: {len(self.gathered_knowledge)} passages from "
            f"{len(self.source_names())} sources"
            + (
                f", {self.recalled_count} recalled from past research"
                if self.recalled_count
                else ""
            )
            + (
                f", {self.prior_count} from earlier in this session"
                if self.prior_count
                else ""
            )
        )
        titles: dict[str, None] = {}
        for c in self.gathered_knowledge:
            if len(titles) >= max_titles:
                break
            titles.setdefault(f"[{c.source_name}] {c.source_title}"[:120], None)
        for t in titles:
            lines.append(f"  - {t}")
        for v in self.verification_results[-4:]:
            lines.append(f'Checked claim "{v.claim[:120]}": {v.verdict}')
        if self.expanded_topics:
            lines.append("Expanded into: " + "; ".join(self.expanded_topics))
        if self.gaps:
            lines.append("Known gaps: " + "; ".join(self.gaps[:5]))
        if self.completed_steps:
            lines.append("Steps so far:")
            for done in self.completed_steps[-6:]:
                lines.append(
                    f"  {done.iteration + 1}. {done.step.action}: {done.summary[:160]}"
                )
        return "\n".join(lines)

    def audit(self) -> dict[str, Any]:
        """What is stored with the turn: the run's outcome and every step,
        without the evidence text (that lives in the vector store)."""
        return {
            "agent": self.agent,
            "iterations": self.iteration,
            "max_iterations": self.max_iterations,
            "confidence": round(self.confidence, 3),
            "status": self.status,
            "insufficient": self.insufficient,
            "prior_passages": self.prior_count,
            "tools_used": self.tools_used(),
            "sub_queries": self.sub_queries_generated,
            "sources_searched": self.sources_searched,
            "verifications": [v.model_dump() for v in self.verification_results],
            "expanded_topics": self.expanded_topics,
            "steps": [s.model_dump(mode="json") for s in self.completed_steps],
        }


AgentEventType = Literal[
    "thinking",
    "action",
    "action_complete",
    "evaluation",
    "status",
    "source_complete",
    "source_error",
    "token",
]

_SSE_NAMES: dict[str, str] = {
    "thinking": "agent_thinking",
    "action": "agent_action",
    "action_complete": "agent_action_complete",
    "evaluation": "agent_evaluation",
    "status": "status",
    "source_complete": "source_complete",
    "source_error": "source_error",
    "token": "token",
}


class AgentEvent(BaseModel):
    """Something the agent reports while it works."""

    type: AgentEventType
    data: dict[str, Any] = Field(default_factory=dict)

    @property
    def sse_name(self) -> str:
        return _SSE_NAMES[self.type]

    def to_sse(self) -> dict[str, str]:
        """The ``{"event", "data"}`` dict ``EventSourceResponse`` sends."""
        return {"event": self.sse_name, "data": json.dumps(self.data)}
