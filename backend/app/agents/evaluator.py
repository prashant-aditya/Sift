"""How sure the agent is that it can answer (CP-4.3.x).

Confidence blends measurable signals of the gathered evidence with a short,
low-temperature LLM judgement of it:

- up: the evidence covers the question's terms, several sources and several
  distinct queries contributed, claims checked out, there are numbers, past
  research agrees;
- down: claims were contradicted, everything came from one source, the
  evidence misses the question, fewer than 3 distinct queries.

Thresholds (CP-4.3.3): above 0.75 the agent answers; from 0.4 to 0.75 it
keeps researching; when the iteration budget runs out it answers anyway, and
below 0.4 with a "limited evidence" disclaimer.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Literal, Optional, Protocol

from pydantic import BaseModel, Field

from app.agents.state import AgentState
from app.ingestion.chunker import Chunk
from app.retrieval.bm25 import BM25Index
from app.core.prompts import (
    AGENT_EVALUATION_CLAIMS_FOCUS,
    AGENT_EVALUATION_SYSTEM_PROMPT,
    AGENT_EVALUATION_USER_TEMPLATE,
)
from app.sources.text import keywords

logger = logging.getLogger(__name__)

SYNTHESIZE_ABOVE = 0.75
INSUFFICIENT_BELOW = 0.4

#: Weights of the evidence signals (they sum to 1).
WEIGHTS: dict[str, float] = {
    "relevance": 0.30,
    "source_diversity": 0.20,
    "query_diversity": 0.15,
    "agreement": 0.15,
    "volume": 0.10,
    "quantitative": 0.05,
    "past_research": 0.05,
}
#: How much the LLM's judgement counts against the signals.
LLM_WEIGHT = 0.6

_NUMBER = re.compile(
    r"\b\d+(?:[.,]\d+)?\s?(?:%|percent|ms|s\b|sec|seconds|x\b|times|gb|mb|kb|tb|k\b|m\b|million|billion|rps|qps|ops)",
    re.IGNORECASE,
)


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


Decision = Literal["continue", "synthesize"]


#: How many passages the model judges.
JUDGE_PASSAGES = 14


def evidence_for_judge(state: AgentState, limit: int = JUDGE_PASSAGES) -> list[Chunk]:
    """The passages the model judges: the ones most about the question
    (BM25), so evidence from later searches counts as much as the first
    search's, whatever order it arrived in."""
    chunks = state.gathered_knowledge
    if len(chunks) <= limit:
        return list(chunks)
    hits = BM25Index().fit([c.text for c in chunks]).query(state.topic, top_k=limit)
    picked = [chunks[h.doc_index] for h in hits]
    if len(picked) < limit:
        seen = {h.doc_index for h in hits}
        picked += [c for i, c in enumerate(chunks) if i not in seen][
            : limit - len(picked)
        ]
    return picked


class Evaluation(BaseModel):
    confidence: float
    heuristic: float
    llm_confidence: Optional[float] = None
    decision: Decision
    insufficient: bool = False
    gaps: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    #: The claims the evidence supports best, from the model (specialists
    #: report them to the coordinator; empty without a model).
    key_claims: list[str] = Field(default_factory=list)
    signals: dict[str, float] = Field(default_factory=dict)


def decide(confidence: float, *, last_iteration: bool) -> tuple[Decision, bool]:
    """The thresholds: (decision, answer needs the limited-evidence note)."""
    if confidence > SYNTHESIZE_ABOVE:
        return "synthesize", False
    if last_iteration:
        return "synthesize", confidence < INSUFFICIENT_BELOW
    return "continue", False


class AgentEvaluator:
    """Scores the evidence after each iteration."""

    def __init__(
        self,
        llm: Optional[_JsonLLM] = None,
        *,
        llm_weight: float = LLM_WEIGHT,
        claims_focus: str = "",
    ) -> None:
        self._llm = llm
        self._llm_weight = llm_weight
        #: What a specialist's key claims should be about (CP-4.4.1/4.4.2).
        self._claims_focus = claims_focus

    # -- signals -----------------------------------------------------------

    def signals(self, state: AgentState) -> dict[str, float]:
        """Each signal in 0..1 (``contradiction`` and ``single_source`` are
        penalties)."""
        chunks = state.gathered_knowledge
        if not chunks:
            return {name: 0.0 for name in WEIGHTS} | {
                "contradiction": 0.0,
                "single_source": 0.0,
            }

        text = " ".join(c.text.lower() for c in chunks)
        terms = keywords(state.topic)
        relevance = (sum(1 for t in terms if t in text) / len(terms)) if terms else 0.5
        n_sources = len(state.source_names())
        n_queries = len(state.unique_queries())

        checked = state.verification_results
        supported = sum(1 for v in checked if v.verdict == "supported")
        contradicted = sum(1 for v in checked if v.verdict == "contradicted")
        if checked:
            agreement = max(
                0.0, min(1.0, 0.5 + 0.5 * (supported - contradicted) / len(checked))
            )
        else:
            # No claim checked yet: several sources is weak evidence of agreement.
            agreement = 0.5 if n_sources >= 2 else 0.2

        return {
            "relevance": round(relevance, 3),
            "source_diversity": min(1.0, n_sources / 3),
            "query_diversity": min(1.0, n_queries / 3),
            "agreement": round(agreement, 3),
            "volume": min(1.0, len(chunks) / 8),
            "quantitative": 1.0 if _NUMBER.search(text) else 0.0,
            "past_research": 1.0 if state.recalled_count else 0.0,
            "contradiction": min(1.0, contradicted / 2),
            "single_source": 1.0 if n_sources == 1 else 0.0,
        }

    def heuristic_score(self, state: AgentState) -> tuple[float, dict[str, float]]:
        sig = self.signals(state)
        if not state.gathered_knowledge:
            return 0.0, sig
        score = sum(WEIGHTS[name] * sig[name] for name in WEIGHTS)
        score -= 0.15 * sig["contradiction"] * 2  # up to -0.3
        score -= 0.10 * sig["single_source"]
        return max(0.0, min(1.0, score)), sig

    def heuristic_gaps(self, state: AgentState) -> list[str]:
        text = " ".join(c.text.lower() for c in state.gathered_knowledge)
        missing = [t for t in keywords(state.topic) if t not in text]
        return [f"No evidence yet about {t}" for t in missing[:3]]

    # -- evaluation ----------------------------------------------------------

    async def evaluate(
        self,
        state: AgentState,
        *,
        last_iteration: bool = False,
        timeout_s: Optional[float] = None,
    ) -> Evaluation:
        heuristic, sig = self.heuristic_score(state)
        gaps = self.heuristic_gaps(state)
        contradictions = [
            f'Sources contradict: "{v.claim[:100]}"'
            for v in state.verification_results
            if v.verdict == "contradicted"
        ]
        confidence = heuristic
        llm_conf: Optional[float] = None
        key_claims: list[str] = []

        if self._llm is not None and state.gathered_knowledge:
            judged = await self._judge(state, timeout_s=timeout_s)
            if judged is not None:
                llm_conf = judged["confidence"]
                confidence = (
                    1 - self._llm_weight
                ) * heuristic + self._llm_weight * llm_conf
                if judged["contradictions"]:
                    contradictions += [
                        c for c in judged["contradictions"] if c not in contradictions
                    ]
                    confidence -= 0.05 * min(3, len(judged["contradictions"]))
                if judged["agree"] == "contradict":
                    confidence -= 0.1
                if judged["addresses"] is False:
                    confidence = min(confidence, 0.35)
                if judged["gaps"]:
                    gaps = judged["gaps"]
                key_claims = judged["key_claims"]

        confidence = round(max(0.0, min(1.0, confidence)), 3)
        decision, insufficient = decide(confidence, last_iteration=last_iteration)
        return Evaluation(
            confidence=confidence,
            heuristic=round(heuristic, 3),
            llm_confidence=llm_conf,
            decision=decision,
            insufficient=insufficient,
            gaps=gaps[:3],
            contradictions=contradictions[:3],
            key_claims=key_claims,
            signals=sig,
        )

    async def _judge(
        self, state: AgentState, *, timeout_s: Optional[float] = None
    ) -> Optional[dict[str, Any]]:
        """The LLM's view of the evidence, or ``None`` when it can't say."""
        assert self._llm is not None
        evidence = "\n".join(
            f"[{i}] ({c.source_name} — {c.source_title[:80]}) {c.text[:300].strip()}"
            for i, c in enumerate(evidence_for_judge(state), 1)
        )
        system = AGENT_EVALUATION_SYSTEM_PROMPT
        if self._claims_focus:
            system += AGENT_EVALUATION_CLAIMS_FOCUS.format(focus=self._claims_focus)
        try:
            data = await asyncio.wait_for(
                self._llm.generate_json(
                    system=system,
                    prompt=AGENT_EVALUATION_USER_TEMPLATE.format(
                        query=state.question_for_model(1500),
                        count=len(state.gathered_knowledge),
                        sources=len(state.source_names()),
                        evidence=evidence,
                    ),
                    role="agent_evaluate",
                    temperature=0.0,
                    max_tokens=550,
                ),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "Agent: evaluation call took over %.0f s; using signals only",
                timeout_s or 0,
            )
            return None
        except Exception:
            logger.exception("Agent: evaluation call failed; using signals only")
            return None
        if not data:
            return None
        try:
            conf = float(data.get("confidence"))
        except (TypeError, ValueError):
            return None
        addresses = data.get("addresses_question")
        return {
            "confidence": max(0.0, min(1.0, conf)),
            "addresses": addresses if isinstance(addresses, bool) else None,
            "agree": str(data.get("sources_agree") or "").lower(),
            "contradictions": [
                str(x)[:160]
                for x in (data.get("contradictions") or [])
                if str(x).strip()
            ][:3],
            "gaps": [str(x)[:120] for x in (data.get("gaps") or []) if str(x).strip()][
                :3
            ],
            "key_claims": [
                str(x).strip()[:240]
                for x in (data.get("key_claims") or [])
                if isinstance(x, str) and x.strip()
            ][:3],
        }
