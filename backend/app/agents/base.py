"""Who is reasoning: the profile a ReAct loop runs as.

Sprint 11 has one general research agent, the coordinator. The specialists
of Sprint 12 (academic, practitioner, fact-check) are further profiles run
by the same loop, each with its own focus and preferred sources.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.agents.state import AgentType


@dataclass(frozen=True)
class AgentProfile:
    agent_type: AgentType
    #: One sentence for the reasoning prompt: what this agent is good at.
    focus: str
    #: Sources to try first, when the user allowed them; empty means any.
    preferred_sources: tuple[str, ...] = field(default_factory=tuple)


COORDINATOR = AgentProfile(
    agent_type="coordinator",
    focus=(
        "A careful general researcher: break hard questions into parts, use "
        "a mix of sources, check important claims and stop once the evidence "
        "answers the question."
    ),
)
