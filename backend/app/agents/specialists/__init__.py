"""Specialist agents the coordinator dispatches (Sprint 12)."""

from __future__ import annotations

from app.agents.specialists.academic import ACADEMIC, AcademicAgent
from app.agents.specialists.base import (
    AgentDeps,
    SpecialistAgent,
    SpecialistOutcome,
    SpecialistRequest,
    failed_outcome,
)
from app.agents.specialists.factcheck import FACTCHECK, FactCheckAgent
from app.agents.specialists.practitioner import PRACTITIONER, PractitionerAgent

#: The research specialists by type (the fact-check agent runs separately,
#: after them).
SPECIALISTS: dict[str, type[SpecialistAgent]] = {
    "academic": AcademicAgent,
    "practitioner": PractitionerAgent,
}


def specialist_for(agent_type: str) -> SpecialistAgent:
    try:
        return SPECIALISTS[agent_type]()
    except KeyError:
        raise ValueError(f"Unknown specialist agent: {agent_type}") from None


__all__ = [
    "ACADEMIC",
    "FACTCHECK",
    "PRACTITIONER",
    "SPECIALISTS",
    "AcademicAgent",
    "AgentDeps",
    "FactCheckAgent",
    "PractitionerAgent",
    "SpecialistAgent",
    "SpecialistOutcome",
    "SpecialistRequest",
    "failed_outcome",
    "specialist_for",
]
