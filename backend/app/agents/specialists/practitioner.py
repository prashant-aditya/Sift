"""The practitioner agent: real-world experience (CP-4.4.2)."""

from __future__ import annotations

from app.agents.base import AgentProfile
from app.agents.specialists.base import SpecialistAgent

PRACTITIONER = AgentProfile(
    agent_type="practitioner",
    focus=(
        "An experienced engineer: look for what happens in practice, such as "
        "production experience, operational pain points, scale, costs, "
        "failure stories and lessons learned from people who ran it."
    ),
    # Stack Overflow (a plugin) counts as practice too, when installed.
    preferred_sources=("reddit", "hackernews", "duckduckgo", "stackoverflow"),
    extracts="real-world pain points, the scale it was used at, and production lessons",
)


class PractitionerAgent(SpecialistAgent):
    profile = PRACTITIONER
