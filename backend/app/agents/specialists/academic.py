"""The academic agent: papers and theory (CP-4.4.1)."""

from __future__ import annotations

from app.agents.base import AgentProfile
from app.agents.specialists.base import SpecialistAgent

ACADEMIC = AgentProfile(
    agent_type="academic",
    focus=(
        "An academic researcher: look for rigorous, peer-reviewed or "
        "reference evidence, how results were obtained (methodology), "
        "quantitative results and the theory behind them. Prefer papers and "
        "reference works over opinion."
    ),
    preferred_sources=("arxiv", "wikipedia"),
    extracts="methodology, quantitative results and theoretical frameworks",
)


class AcademicAgent(SpecialistAgent):
    profile = ACADEMIC
