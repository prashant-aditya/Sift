"""Who is reasoning: the profile a ReAct loop runs as.

The coordinator researches simple questions itself (Sprint 11). The
specialists of Sprint 12 (``app/agents/specialists``) are further profiles:
the academic and practitioner agents run the same loop with their own focus
and preferred sources; the fact-check agent verifies their claims.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.agents.state import AgentType

#: The longest one agent model call (reason, evaluate, route) may take. The
#: model usually answers in 1–2 s; a call that hangs would otherwise hold the
#: whole team until a task or request limit ends it.
MODEL_CALL_TIMEOUT_S = 20.0
#: The least time a call gets, even when the agent's budget is nearly spent.
MIN_MODEL_CALL_TIMEOUT_S = 5.0


def model_call_timeout(remaining_s: Optional[float]) -> float:
    """How long the next model call may take, given the time left (if any)."""
    if remaining_s is None:
        return MODEL_CALL_TIMEOUT_S
    return max(MIN_MODEL_CALL_TIMEOUT_S, min(MODEL_CALL_TIMEOUT_S, remaining_s))


@dataclass(frozen=True)
class AgentProfile:
    agent_type: AgentType
    #: One sentence for the reasoning prompt: what this agent is good at.
    focus: str
    #: Sources to try first, when the user allowed them; empty means any.
    preferred_sources: tuple[str, ...] = field(default_factory=tuple)
    #: What its key claims should be about (the evaluator's claims focus).
    extracts: str = ""


COORDINATOR = AgentProfile(
    agent_type="coordinator",
    focus=(
        "A careful general researcher: break hard questions into parts, use "
        "a mix of sources, check important claims and stop once the evidence "
        "answers the question."
    ),
)
