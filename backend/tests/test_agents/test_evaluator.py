"""CP-4.3.x: confidence scoring and the answer thresholds."""

from __future__ import annotations

import pytest

from app.agents.evaluator import (
    JUDGE_PASSAGES,
    evidence_for_judge,
    INSUFFICIENT_BELOW,
    SYNTHESIZE_ABOVE,
    WEIGHTS,
    AgentEvaluator,
    decide,
)
from app.agents.state import AgentState, VerificationResult
from tests.test_agents.fakes import HangingLLM, ScriptedLLM, chunk, make_state

SOURCES = ("wikipedia", "arxiv", "hackernews")


def _evidence(state: AgentState, n: int, *, sources=SOURCES, relevant=True) -> None:
    for i in range(n):
        source = sources[i % len(sources)]
        text = (
            f"PostgreSQL MVCC note {i}: vacuum reclaims 40% more space."
            if relevant
            else f"Gardening tip number {i}."
        )
        state.gathered_knowledge.append(chunk(source, text))


def _searched(state: AgentState, *queries: str) -> None:
    for q in queries:
        state.record_search("wikipedia", q)


def _strong() -> AgentState:
    state = make_state()
    _evidence(state, 9)
    _searched(state, "postgresql mvcc", "mvcc vacuum", "mvcc snapshots")
    state.verification_results = [
        VerificationResult(claim="Readers never block writers", verdict="supported")
    ]
    state.recalled_count = 1
    return state


class TestThresholds:
    def test_weights_sum_to_one(self):
        assert sum(WEIGHTS.values()) == pytest.approx(1.0)

    @pytest.mark.parametrize(
        "confidence,last,expected",
        [
            (0.80, False, ("synthesize", False)),
            (0.75, False, ("continue", False)),
            (0.50, False, ("continue", False)),
            (0.10, False, ("continue", False)),
            (0.50, True, ("synthesize", False)),
            (0.39, True, ("synthesize", True)),
        ],
    )
    def test_decide(self, confidence, last, expected):
        assert decide(confidence, last_iteration=last) == expected
        assert SYNTHESIZE_ABOVE == 0.75 and INSUFFICIENT_BELOW == 0.4


class TestHeuristics:
    async def test_no_evidence_means_no_confidence(self):
        evaluation = await AgentEvaluator().evaluate(make_state())
        assert evaluation.confidence == 0.0
        assert evaluation.decision == "continue"
        assert evaluation.gaps == [
            "No evidence yet about postgresql",
            "No evidence yet about mvcc",
        ]

    async def test_agreeing_sources_give_high_confidence(self):
        evaluation = await AgentEvaluator().evaluate(_strong())
        assert evaluation.confidence > SYNTHESIZE_ABOVE
        assert evaluation.decision == "synthesize"
        assert evaluation.signals["source_diversity"] == 1.0
        assert evaluation.signals["quantitative"] == 1.0
        assert evaluation.gaps == [] and evaluation.contradictions == []

    async def test_contradictions_lower_confidence(self):
        agreeing = await AgentEvaluator().evaluate(_strong())
        state = _strong()
        state.verification_results = [
            VerificationResult(
                claim="Readers never block writers", verdict="contradicted"
            )
        ]
        contradicted = await AgentEvaluator().evaluate(state)
        assert contradicted.confidence < agreeing.confidence - 0.2
        assert contradicted.decision == "continue"
        assert contradicted.contradictions == [
            'Sources contradict: "Readers never block writers"'
        ]

    async def test_a_single_source_is_penalized(self):
        many = make_state()
        _evidence(many, 6)
        _searched(many, "a", "b", "c")
        one = make_state()
        _evidence(one, 6, sources=("wikipedia",))
        _searched(one, "a", "b", "c")
        evaluator = AgentEvaluator()
        assert (await evaluator.evaluate(one)).confidence < (
            await evaluator.evaluate(many)
        ).confidence - 0.2

    async def test_irrelevant_evidence_scores_low_and_names_gaps(self):
        state = make_state()
        _evidence(state, 8, relevant=False)
        _searched(state, "a", "b", "c")
        evaluation = await AgentEvaluator().evaluate(state)
        assert evaluation.signals["relevance"] == 0.0
        assert evaluation.confidence < 0.75
        assert "No evidence yet about mvcc" in evaluation.gaps

    async def test_confidence_grows_as_evidence_accumulates(self):
        state = make_state()
        evaluator = AgentEvaluator()
        scores = []
        for round_, query in enumerate(
            ["postgresql mvcc", "mvcc vacuum", "mvcc tuning"]
        ):
            _evidence(state, 3, sources=SOURCES[: round_ + 1])
            _searched(state, query)
            scores.append((await evaluator.evaluate(state)).confidence)
        assert scores == sorted(scores) and scores[0] < scores[-1]


class TestWithTheModel:
    async def test_blends_the_models_judgement_with_the_signals(self):
        state = make_state()
        _evidence(state, 4, sources=("wikipedia", "arxiv"))
        _searched(state, "postgresql mvcc")
        heuristic = (await AgentEvaluator().evaluate(state)).confidence
        llm = ScriptedLLM(
            agent_evaluate={"confidence": 0.9, "addresses_question": True}
        )
        evaluation = await AgentEvaluator(llm).evaluate(state)
        assert evaluation.llm_confidence == 0.9
        assert evaluation.heuristic == heuristic
        assert evaluation.confidence == pytest.approx(
            0.4 * heuristic + 0.6 * 0.9, abs=1e-3
        )
        [call] = llm.calls_for("agent_evaluate")
        assert call["temperature"] == 0.0
        assert "How does PostgreSQL MVCC work?" in call["prompt"]

    async def test_the_model_judges_the_most_relevant_passages(self):
        # A noisy first search, then a search that found the answer: the
        # model must see the later passage, not only the first 14.
        state = make_state()
        state.gathered_knowledge.extend(
            chunk("reddit", f"Unrelated thread number {i} about gardening tools.")
            for i in range(20)
        )
        state.gathered_knowledge.append(
            chunk(
                "arxiv",
                "PostgreSQL MVCC keeps row versions so readers never block writers.",
            )
        )
        llm = ScriptedLLM(
            agent_evaluate={"confidence": 0.8, "addresses_question": True}
        )
        await AgentEvaluator(llm).evaluate(state)
        [call] = llm.calls_for("agent_evaluate")
        assert "readers never block writers" in call["prompt"]
        picked = evidence_for_judge(state)
        assert len(picked) == JUDGE_PASSAGES
        assert picked[0].source_name == "arxiv"

    def test_small_evidence_sets_are_judged_whole(self):
        state = make_state()
        state.gathered_knowledge.extend(chunk(text=f"Passage {i}") for i in range(3))
        assert evidence_for_judge(state) == state.gathered_knowledge

    async def test_evidence_that_misses_the_question_is_capped(self):
        llm = ScriptedLLM(
            agent_evaluate={"confidence": 0.95, "addresses_question": False}
        )
        evaluation = await AgentEvaluator(llm).evaluate(_strong())
        assert evaluation.confidence == 0.35
        assert evaluation.decision == "continue"

    async def test_the_judge_is_told_thin_evidence_still_addresses_the_question(
        self,
    ):
        llm = ScriptedLLM(agent_evaluate={"confidence": 0.4})
        await AgentEvaluator(llm).evaluate(_strong())
        system = llm.calls_for("agent_evaluate")[0]["system"]
        assert "addresses_question: false only when" in system
        assert "thin or shallow is\ntrue" in system

    async def test_a_hung_judge_call_falls_back_to_signals(self):
        evaluation = await AgentEvaluator(HangingLLM("agent_evaluate")).evaluate(
            _strong(), timeout_s=0.05
        )
        assert evaluation.llm_confidence is None
        assert evaluation.confidence == evaluation.heuristic

    async def test_model_contradictions_and_gaps_are_used(self):
        llm = ScriptedLLM(
            agent_evaluate={
                "confidence": 0.8,
                "sources_agree": "contradict",
                "contradictions": ["Docs and blog disagree on vacuum cost"],
                "gaps": ["No benchmark numbers"],
            }
        )
        evaluation = await AgentEvaluator(llm).evaluate(_strong())
        expected = 0.4 * evaluation.heuristic + 0.6 * 0.8 - 0.05 - 0.1
        assert evaluation.confidence == pytest.approx(expected, abs=1e-3)
        assert evaluation.contradictions == ["Docs and blog disagree on vacuum cost"]
        assert evaluation.gaps == ["No benchmark numbers"]

    @pytest.mark.parametrize(
        "reply",
        [RuntimeError("model down"), None, {"confidence": "very"}, {"gaps": []}],
    )
    async def test_falls_back_to_the_signals_when_the_model_fails(self, reply):
        state = _strong()
        heuristic = (await AgentEvaluator().evaluate(state)).confidence
        evaluation = await AgentEvaluator(ScriptedLLM(agent_evaluate=reply)).evaluate(
            state
        )
        assert evaluation.confidence == heuristic
        assert evaluation.llm_confidence is None

    async def test_does_not_ask_the_model_without_evidence(self):
        llm = ScriptedLLM(agent_evaluate={"confidence": 1.0})
        evaluation = await AgentEvaluator(llm).evaluate(make_state())
        assert evaluation.confidence == 0.0 and llm.calls == []

    async def test_out_of_range_confidence_is_clamped(self):
        llm = ScriptedLLM(agent_evaluate={"confidence": 7})
        evaluation = await AgentEvaluator(llm).evaluate(_strong())
        assert evaluation.llm_confidence == 1.0 and evaluation.confidence <= 1.0

    async def test_last_iteration_with_low_confidence_is_insufficient(self):
        state = make_state()
        _evidence(state, 1, sources=("wikipedia",), relevant=False)
        evaluation = await AgentEvaluator().evaluate(state, last_iteration=True)
        assert evaluation.confidence < INSUFFICIENT_BELOW
        assert evaluation.decision == "synthesize" and evaluation.insufficient
