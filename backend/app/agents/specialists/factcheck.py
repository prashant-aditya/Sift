"""The fact-check agent: verifies the other agents' claims (CP-4.4.3).

It runs after the academic and practitioner agents. It takes their most
important claims and checks each one against primary-leaning sources (the
verify tool searches Wikipedia, arXiv and Stack Overflow first, but any
source the user allowed can be used), all claims at once. Each claim is one
step of its trace: supported, contradicted or unclear.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from typing import Optional

from app.agents.base import AgentProfile
from app.agents.react_loop import source_event
from app.agents.specialists.base import Emit, SpecialistOutcome
from app.agents.state import (
    AgentEvent,
    AgentFindings,
    AgentState,
    AgentStep,
    AgentType,
    CompletedStep,
)
from app.agents.tools import (
    VERIFY_PREFERRED_SOURCES,
    AgentToolRegistry,
    ResearchEnv,
    ToolResult,
)

FACTCHECK = AgentProfile(
    agent_type="factcheck",
    focus=(
        "A fact-checker: verify the other agents' key claims against primary "
        "sources, and point out contradictions and one-sided evidence."
    ),
)

AGENT_LABELS: dict[str, str] = {
    "coordinator": "coordinator",
    "academic": "academic",
    "practitioner": "practitioner",
    "factcheck": "fact-check",
}

#: How much each verdict counts towards the fact-check's confidence.
_VERDICT_SCORE = {"supported": 1.0, "unclear": 0.5, "contradicted": 0.0}


class FactCheckAgent:
    profile = FACTCHECK
    max_claims = 3

    @property
    def agent_type(self) -> AgentType:
        return self.profile.agent_type

    @classmethod
    def claims_to_check(
        cls, findings: Sequence[AgentFindings], limit: Optional[int] = None
    ) -> list[tuple[AgentType, str]]:
        """The claims to verify: each agent's best claim first, then their
        second ones, and so on; repeats are skipped."""
        limit = cls.max_claims if limit is None else limit
        picked: list[tuple[AgentType, str]] = []
        seen: set[str] = set()
        depth = max((len(f.key_claims) for f in findings), default=0)
        for i in range(depth):
            for f in findings:
                if i >= len(f.key_claims):
                    continue
                claim = " ".join(f.key_claims[i].split())
                key = claim.lower().rstrip(".")
                if not claim or key in seen:
                    continue
                seen.add(key)
                picked.append((f.agent, claim))
                if len(picked) >= limit:
                    return picked
        return picked

    async def run(
        self,
        claims: Sequence[tuple[AgentType, str]],
        state: AgentState,
        env: ResearchEnv,
        emit: Emit,
        *,
        registry: Optional[AgentToolRegistry] = None,
    ) -> SpecialistOutcome:
        """Verify every claim at once; *state* holds the other agents'
        evidence, so each claim is judged against it as well."""
        started = time.perf_counter()
        registry = registry or AgentToolRegistry.default()
        agent = self.agent_type
        state.agent = agent
        state.max_iterations = max(1, len(claims))
        seed_ids = {c.chunk_id for c in state.gathered_knowledge}

        steps = [
            AgentStep(
                action="verify",
                reasoning=(
                    f"Checking the {AGENT_LABELS.get(origin, origin)} agent's "
                    "claim against primary sources."
                ),
                params={"claim": claim, "from_agent": origin},
                agent=agent,
            )
            for origin, claim in claims
        ]
        for i, step in enumerate(steps, 1):
            await emit(
                AgentEvent(
                    type="thinking",
                    data={"agent": agent, "iteration": i, "reasoning": step.reasoning},
                )
            )
            await emit(
                AgentEvent(
                    type="action",
                    data={
                        "agent": agent,
                        "iteration": i,
                        "action": "verify",
                        "claim": step.params["claim"],
                        "from_agent": step.params["from_agent"],
                        "sources": [
                            a.name for a in env.pick(prefer=VERIFY_PREFERRED_SOURCES)
                        ],
                    },
                )
            )

        async def check(
            i: int, step: AgentStep
        ) -> tuple[int, AgentStep, ToolResult, int]:
            t0 = time.perf_counter()
            result = await registry.execute("verify", step.params, state, env)
            return i, step, result, int((time.perf_counter() - t0) * 1000)

        tasks = [asyncio.create_task(check(i, s)) for i, s in enumerate(steps, 1)]
        done_steps: list[CompletedStep] = []
        for next_done in asyncio.as_completed(tasks):
            i, step, result, duration_ms = await next_done
            before = state.confidence
            known = {c.chunk_id for c in state.gathered_knowledge}
            state.gathered_knowledge.extend(
                c for c in result.chunks if c.chunk_id not in known
            )
            for source, query in result.searched:
                state.record_search(source, query)
            if result.verification is not None:
                state.verification_results.append(result.verification)
            state.confidence = _confidence(state)
            done = CompletedStep(
                iteration=i - 1,
                step=step,
                summary=result.summary,
                results_count=result.results_count,
                duration_ms=duration_ms,
                confidence_before=before,
                confidence_after=state.confidence,
                source_urls=result.source_urls,
                error=result.error,
            )
            done_steps.append(done)
            for name in result.source_stats:
                await emit(source_event(name, env.source_stats.get(name) or {}))
            await emit(
                AgentEvent(
                    type="action_complete",
                    data={
                        "agent": agent,
                        "iteration": i,
                        "action": "verify",
                        "results_count": result.results_count,
                        "duration_ms": duration_ms,
                        "summary": result.summary,
                    },
                )
            )
            await emit(
                AgentEvent(
                    type="evaluation",
                    data={
                        "agent": agent,
                        "iteration": i,
                        "confidence": state.confidence,
                        "gaps": [],
                        "decision": "synthesize"
                        if len(done_steps) == len(steps)
                        else "continue",
                    },
                )
            )

        done_steps.sort(key=lambda d: d.iteration)
        state.completed_steps.extend(done_steps)
        state.iteration = len(done_steps)
        state.status = "complete"
        verdicts = state.verification_results
        findings = AgentFindings(
            agent=agent,
            key_claims=[v.claim for v in verdicts if v.verdict == "supported"][:3],
            confidence=state.confidence,
            sources_used=sorted(
                {
                    c.source_name
                    for c in state.gathered_knowledge
                    if c.chunk_id not in seed_ids and c.source_name
                }
            ),
            contradictions_found=[
                f'"{v.claim[:120]}": {v.note[:160]}'.rstrip(": ")
                for v in verdicts
                if v.verdict == "contradicted"
            ],
            gaps_identified=[v.claim[:120] for v in verdicts if v.verdict == "unclear"],
            iterations=len(done_steps),
            stop_reason="checked every claim",
        )
        return SpecialistOutcome(
            agent=agent,
            findings=findings,
            steps=done_steps,
            chunks=[c for c in state.gathered_knowledge if c.chunk_id not in seed_ids],
            source_stats=env.source_stats,
            errors=env.errors,
            results_total=env.results_total,
            duration_ms=int((time.perf_counter() - started) * 1000),
            tools_used=["verify"] if done_steps else [],
            verifications=list(verdicts),
        )


def _confidence(state: AgentState) -> float:
    """Share of the checked claims the evidence supports (unclear counts half)."""
    verdicts = state.verification_results
    if not verdicts:
        return 0.0
    score = sum(_VERDICT_SCORE.get(v.verdict, 0.5) for v in verdicts) / len(verdicts)
    return round(score, 3)
