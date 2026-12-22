"""CP-4.1.3 – CP-4.1.6: the Reason → Act → Observe → Evaluate loop."""

from __future__ import annotations

import json
from typing import Any, Optional
from uuid import uuid4

import pytest

from app.agents.base import model_call_timeout
from app.agents.evaluator import AgentEvaluator
from app.agents.react_loop import ReActLoop
from app.agents.state import AGENT_EXPANDED_TAG, AgentEvent, AgentState
from app.agents.tools import AgentToolRegistry
from app.core.prompts import AGENT_INSUFFICIENT_DISCLAIMER
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeAnalyzer,
    FakeMemory,
    FakeRetriever,
    FakeSynth,
    HangingLLM,
    ScriptedLLM,
    chunk,
    hit,
    make_env,
    make_state,
)

QUERY = "How does PostgreSQL MVCC work?"
LONG_QUERY = (
    "How does PostgreSQL MVCC handle concurrent updates under heavy write load?"
)
RELEVANT = "PostgreSQL MVCC keeps old row versions; vacuum reclaims 40% of bloat."
SUB_QUERIES = ["postgresql mvcc row versions", "postgresql vacuum", "mvcc snapshots"]


def _loop(
    *,
    llm: Any = None,
    analyzer: Optional[FakeAnalyzer] = None,
    retriever: Optional[FakeRetriever] = None,
    synth: Optional[FakeSynth] = None,
    **kwargs: Any,
) -> ReActLoop:
    return ReActLoop(
        registry=AgentToolRegistry.default(),
        evaluator=AgentEvaluator(llm),
        retriever=retriever or FakeRetriever(),
        synthesizer=synth or FakeSynth(),
        llm=llm,
        query_analyzer=analyzer,
        **kwargs,
    )


def _sources(
    text: str = RELEVANT, per_query: int = 3, **kwargs: Any
) -> list[FakeAdapter]:
    return [
        FakeAdapter(name, text=text, per_query=per_query, **kwargs)
        for name in ("wikipedia", "arxiv", "hackernews")
    ]


async def _run(loop: ReActLoop, state: AgentState, env) -> list[AgentEvent]:
    return [event async for event in loop.run(state, env)]


def _types(events: list[AgentEvent]) -> list[str]:
    return [e.type for e in events]


def _actions(events: list[AgentEvent]) -> list[str]:
    return [e.data["action"] for e in events if e.type == "action"]


def _answer(events: list[AgentEvent]) -> str:
    return "".join(e.data["content"] for e in events if e.type == "token")


class TestSimpleRun:
    async def test_a_simple_question_takes_two_iterations(self):
        synth = FakeSynth()
        loop = _loop(analyzer=FakeAnalyzer(SUB_QUERIES), synth=synth)
        state = make_state(QUERY)
        events = await _run(loop, state, make_env(_sources()))

        assert _actions(events) == ["decompose", "search"]
        assert state.iteration == 2
        assert state.confidence > 0.75
        assert loop.stop_reason == "confident enough"
        assert state.status == "complete" and not state.insufficient
        assert _answer(events) == "The answer [1]."
        assert synth.calls == [(QUERY, 20)]  # retrieval_top_k
        assert len(loop.relevant) == 20

        assert _types(events) == [
            "thinking", "action", "status", "action_complete", "evaluation",
            "thinking", "action", "status",
            "source_complete", "source_complete", "source_complete",
            "action_complete", "evaluation",
            "status", "status", "token", "token",
        ]  # fmt: skip

    async def test_events_carry_what_the_client_shows(self):
        loop = _loop(analyzer=FakeAnalyzer(SUB_QUERIES))
        events = await _run(loop, make_state(QUERY), make_env(_sources()))
        by_type: dict[str, list[dict]] = {}
        for e in events:
            by_type.setdefault(e.type, []).append(e.data)

        first = by_type["thinking"][0]
        assert first == {
            "agent": "coordinator",
            "iteration": 1,
            "reasoning": "Breaking the question into focused sub-questions first.",
        }
        search = by_type["action"][1]
        assert search["action"] == "search" and search["iteration"] == 2
        assert search["sources"] == ["wikipedia", "arxiv", "hackernews"]
        assert search["queries"] == SUB_QUERIES
        assert by_type["status"][0] == {
            "phase": "decomposed",
            "sub_queries": SUB_QUERIES,
        }
        assert by_type["status"][1]["phase"] == "searching"
        assert by_type["source_complete"][0]["source"] == "wikipedia"
        assert by_type["source_complete"][0]["results_count"] == 9
        done = by_type["action_complete"][1]
        assert done["results_count"] == 27 and done["summary"].startswith(
            "Searched: 27"
        )
        assert by_type["evaluation"][0]["decision"] == "continue"
        assert by_type["evaluation"][1]["decision"] == "synthesize"
        assert [s["phase"] for s in by_type["status"][2:]] == [
            "retrieving",
            "synthesizing",
        ]

    async def test_the_audit_trail_records_every_step(self):
        state = make_state(QUERY)
        await _run(
            _loop(analyzer=FakeAnalyzer(SUB_QUERIES)), state, make_env(_sources())
        )
        first, second = state.completed_steps
        assert first.step.action == "decompose" and first.results_count == 3
        assert second.step.action == "search" and second.results_count == 27
        assert second.confidence_before == 0.0
        assert second.confidence_after == state.confidence
        assert len(second.source_urls) == 27
        assert state.current_plan == []  # every sub-question searched

    async def test_state_still_serializes_after_a_run(self):
        state = make_state(QUERY, user_id=uuid4())
        await _run(
            _loop(analyzer=FakeAnalyzer(SUB_QUERIES)), state, make_env(_sources())
        )
        assert AgentState.model_validate_json(state.model_dump_json()) == state
        json.dumps(state.audit())

    async def test_follow_ups_answer_the_question_in_context(self):
        retriever, synth = FakeRetriever(), FakeSynth()
        state = make_state(QUERY, context_query="Earlier: indexes.\nNow: " + QUERY)
        await _run(_loop(retriever=retriever, synth=synth), state, make_env(_sources()))
        assert synth.calls[0][0] == state.context_query
        assert retriever.calls[0]["query"] == state.context_query
        assert retriever.calls[0]["session_id"] == state.session_id


class TestModelLedRun:
    def _llm(self) -> ScriptedLLM:
        return ScriptedLLM(
            agent_reason=[
                {
                    "action": "search",
                    "reasoning": "Start with the basics on Wikipedia.",
                    "params": {
                        "queries": ["postgresql mvcc"],
                        "sources": ["wikipedia"],
                    },
                },
                {
                    "action": "verify",
                    "reasoning": "Check the key claim.",
                    "params": {"claim": "PostgreSQL MVCC keeps old row versions"},
                },
                {"action": "synthesize", "reasoning": "That answers it."},
            ],
            agent_evaluate={"confidence": 0.6, "addresses_question": True},
            agent_verify={"verdict": "supported", "evidence": [1]},
        )

    async def test_follows_the_models_plan(self):
        llm = self._llm()
        loop = _loop(llm=llm)
        state = make_state(QUERY)
        events = await _run(loop, state, make_env(_sources()))

        assert _actions(events) == ["search", "verify"]
        thinking = [e.data["reasoning"] for e in events if e.type == "thinking"]
        assert thinking == [
            "Start with the basics on Wikipedia.",
            "Check the key claim.",
            "That answers it.",
        ]
        assert loop.stop_reason == "agent chose to answer"
        assert state.iteration == 3
        assert state.verification_results[0].verdict == "supported"
        assert state.tools_used() == ["search", "verify", "synthesize"]
        action = next(e.data for e in events if e.type == "action")
        assert action["sources"] == ["wikipedia"] and action["queries"] == [
            "postgresql mvcc"
        ]
        verify = [e.data for e in events if e.type == "action"][1]
        assert verify["claim"] == "PostgreSQL MVCC keeps old row versions"

    async def test_the_reasoning_prompt_describes_tools_and_progress(self):
        llm = self._llm()
        await _run(_loop(llm=llm), make_state(QUERY), make_env(_sources()))
        first, second, _ = llm.calls_for("agent_reason")
        for name in (
            "decompose",
            "search",
            "refine",
            "verify",
            "recall",
            "expand",
            "synthesize",
        ):
            assert f"- {name}: " in first["system"]
        assert QUERY in first["prompt"]
        assert "wikipedia, arxiv, hackernews" in first["prompt"]
        assert "Iteration: 1 of 8" in first["prompt"]
        assert "Searched: nothing yet" in first["prompt"]
        assert "Iteration: 2 of 8" in second["prompt"]
        assert '- wikipedia: "postgresql mvcc"' in second["prompt"]
        assert first["temperature"] == 0.2

    async def test_expanding_records_the_topic_and_tag(self):
        llm = ScriptedLLM(
            agent_reason=[
                {"action": "search", "params": {"queries": ["postgresql mvcc"]}},
                {"action": "expand", "params": {"topic": "postgresql vacuum"}},
                {"action": "synthesize"},
            ],
            agent_evaluate={"confidence": 0.6},
        )
        state = make_state(QUERY)
        events = await _run(_loop(llm=llm), state, make_env(_sources()))
        assert state.expanded_topics == ["postgresql vacuum"]
        assert state.completed_steps[1].tags == [AGENT_EXPANDED_TAG]
        expand = [e.data for e in events if e.type == "action"][1]
        assert expand["topic"] == "postgresql vacuum"
        assert expand["queries"] == ["postgresql vacuum"]
        # A proposal without reasoning gets a plain default.
        assert next(e for e in events if e.type == "thinking").data["reasoning"] == (
            "Searching for evidence."
        )


class TestGuards:
    @pytest.mark.parametrize(
        "proposal",
        [
            None,
            {"action": "dance"},
            {"action": "synthesize", "reasoning": "Done already"},
            {"action": "recall"},  # signed out
            {"action": "verify", "params": {}},
            {"action": "expand", "params": {"topic": " "}},
            RuntimeError("model down"),
        ],
    )
    async def test_an_unusable_proposal_falls_back_to_the_policy(self, proposal):
        llm = ScriptedLLM(agent_reason=[proposal, {"action": "synthesize"}])
        events = await _run(
            _loop(llm=llm, analyzer=FakeAnalyzer(SUB_QUERIES)),
            make_state(QUERY),
            make_env(_sources()),
        )
        assert _actions(events)[0] == "decompose"

    async def test_does_not_decompose_twice(self):
        llm = ScriptedLLM(agent_reason=[{"action": "decompose"}], agent_evaluate=None)
        events = await _run(
            _loop(llm=llm, analyzer=FakeAnalyzer(SUB_QUERIES)),
            make_state(QUERY),
            make_env(_sources()),
        )
        assert _actions(events)[:2] == ["decompose", "search"]

    async def test_does_not_repeat_a_search(self):
        same = {"action": "search", "params": {"queries": ["postgresql mvcc"]}}
        llm = ScriptedLLM(agent_reason=[same, same, {"action": "synthesize"}])
        state = make_state(QUERY)
        await _run(_loop(llm=llm), state, make_env(_sources(per_query=1)))
        second = state.completed_steps[1].step
        assert second.action != "search" or second.params != same["params"]

    async def test_does_not_stop_with_low_confidence_while_it_can_continue(self):
        llm = ScriptedLLM(
            agent_reason=[
                {"action": "search", "params": {"queries": ["gardening"]}},
                {"action": "synthesize"},
                {"action": "synthesize"},
            ],
        )
        state = make_state(QUERY, max_iterations=3)
        env = make_env([FakeAdapter("wikipedia", text="Gardening tips.", per_query=1)])
        await _run(_loop(llm=llm), state, env)
        # Iteration 2's synthesize was replaced; iteration 3's (the last) stands.
        assert [s.step.action for s in state.completed_steps][:2] == [
            "search",
            "refine",
        ]

    async def test_recall_runs_once(self):
        llm = ScriptedLLM(agent_reason=[{"action": "recall"}, {"action": "recall"}])
        state = make_state(QUERY, max_iterations=2)
        env = make_env(
            _sources(), memory=FakeMemory([hit("old", "other")]), user_id=uuid4()
        )
        await _run(_loop(llm=llm), state, env)
        assert [s.step.action for s in state.completed_steps] == ["recall", "search"]


class TestRecovery:
    async def test_refines_a_query_that_found_nothing(self):
        wiki = FakeAdapter(
            "wikipedia", text=RELEVANT, per_query=1, empty_for=(LONG_QUERY,)
        )
        state = make_state(LONG_QUERY)
        events = await _run(_loop(), state, make_env([wiki]))
        assert _actions(events)[:2] == ["search", "refine"]
        assert wiki.calls[:2] == [LONG_QUERY, "postgresql mvcc concurrent"]
        refine = [e.data for e in events if e.type == "action"][1]
        assert refine["queries"] == ["postgresql mvcc concurrent"]
        assert state.completed_steps[0].results_count == 0
        assert state.completed_steps[1].results_count == 1

    async def test_stops_at_max_iterations_with_a_disclaimer(self):
        wiki = FakeAdapter("wikipedia", text="Gardening tips for spring.", per_query=2)
        loop = _loop()
        state = make_state(QUERY, max_iterations=3)
        events = await _run(loop, state, make_env([wiki]))
        assert state.iteration == 3
        assert loop.stop_reason == "iteration budget reached"
        assert state.confidence < 0.4 and state.insufficient
        tokens = [e.data["content"] for e in events if e.type == "token"]
        assert tokens[0] == AGENT_INSUFFICIENT_DISCLAIMER.format(
            confidence=state.confidence
        )
        assert tokens[1:] == ["The ", "answer [1]."]
        assert events[-4].data == {"phase": "synthesizing"}

    async def test_no_evidence_at_all_still_ends_in_an_answer(self):
        synth = FakeSynth(("No sources.",))
        state = make_state(QUERY, max_iterations=2)
        events = await _run(
            _loop(synth=synth), state, make_env([FakeAdapter("wikipedia", per_query=0)])
        )
        assert state.iteration == 2 and not state.insufficient
        assert synth.calls == [(QUERY, 0)]
        assert _answer(events) == "No sources."

    async def test_keeps_going_when_the_model_fails_entirely(self):
        llm = ScriptedLLM(
            agent_reason=RuntimeError("down"), agent_evaluate=RuntimeError("down")
        )
        loop = _loop(llm=llm, analyzer=FakeAnalyzer(SUB_QUERIES))
        state = make_state(QUERY)
        events = await _run(loop, state, make_env(_sources()))
        assert _actions(events) == ["decompose", "search"]
        assert len(llm.calls_for("agent_reason")) == 2
        assert len(llm.calls_for("agent_evaluate")) == 1
        assert _answer(events) == "The answer [1]."

    async def test_a_failed_decomposition_searches_the_question(self):
        state = make_state(QUERY)
        events = await _run(
            _loop(analyzer=FakeAnalyzer(fail=True)), state, make_env(_sources())
        )
        assert state.sub_queries_generated == [QUERY]
        assert [e.data for e in events if e.type == "action"][1]["queries"] == [QUERY]

    async def test_a_failed_retrieval_ranks_passages_by_keywords(self):
        loop = _loop(retriever=FakeRetriever(fail=True))
        await _run(loop, make_state(QUERY), make_env(_sources()))
        assert loop.relevant
        assert loop.relevant[0].citation_id.startswith(
            loop.relevant[0].chunk.source_name
        )

    async def test_failing_sources_are_reported_once_per_source(self):
        env = make_env(
            [
                FakeAdapter("wikipedia", text=RELEVANT),
                FakeAdapter("arxiv", error="rate limited (HTTP 429)"),
            ]
        )
        events = await _run(_loop(), make_state(QUERY, max_iterations=1), env)
        errors = [e.data for e in events if e.type == "source_error"]
        assert errors == [{"source": "arxiv", "error": "rate limited (HTTP 429)"}]
        assert env.errors == ["arxiv: rate limited (HTTP 429)"]

    async def test_recalls_past_research_when_signed_in(self):
        memory = FakeMemory([hit("old", "another-session")])
        env = make_env(
            [FakeAdapter("wikipedia", text=RELEVANT, per_query=1)],
            memory=memory,
            user_id=uuid4(),
        )
        state = make_state(QUERY)
        await _run(_loop(), state, env)
        assert "recall" in state.tools_used()
        assert state.recalled_count == 1


class TestTimeBudget:
    async def test_stops_researching_when_time_runs_out(self):
        times = iter([0.0, 0.0, 100.0])
        loop = _loop(time_budget_s=10, clock=lambda: next(times, 100.0))
        state = make_state(QUERY)
        env = make_env([FakeAdapter("wikipedia", text=RELEVANT, per_query=2)])
        events = await _run(loop, state, env)
        assert state.iteration == 1
        assert loop.stop_reason == "time budget reached"
        assert _answer(events) == "The answer [1]."

    async def test_keeps_looking_while_it_has_nothing(self):
        loop = _loop(time_budget_s=1, clock=iter([0.0] + [50.0] * 20).__next__)
        state = make_state(QUERY, max_iterations=3)
        await _run(loop, state, make_env([FakeAdapter("wikipedia", per_query=0)]))
        assert state.iteration == 3


class TestModelCallLimits:
    @pytest.mark.parametrize(
        "remaining, expected",
        [(None, 20.0), (100.0, 20.0), (8.0, 8.0), (1.0, 5.0), (-3.0, 5.0)],
    )
    def test_a_call_gets_the_time_left_within_limits(self, remaining, expected):
        assert model_call_timeout(remaining) == expected

    async def test_a_hung_reasoning_call_falls_back_to_the_policy(
        self, short_model_calls
    ):
        llm = HangingLLM("agent_reason", agent_evaluate={"confidence": 0.9})
        loop = _loop(llm=llm, analyzer=FakeAnalyzer(SUB_QUERIES))
        state = make_state(LONG_QUERY)
        events = await _run(loop, state, make_env(_sources()))
        assert llm.calls_for("agent_reason")
        assert _actions(events)[0] == "decompose"
        assert _answer(events) == "The answer [1]."

    async def test_no_tool_starts_once_reasoning_used_up_the_budget(self):
        now = [0.0]

        def slow_reply(_prompt: str) -> dict[str, Any]:
            now[0] = 100.0
            return {"action": "search", "params": {"query": "mvcc"}, "reasoning": "r"}

        loop = _loop(
            llm=ScriptedLLM(agent_reason=slow_reply),
            time_budget_s=10,
            clock=lambda: now[0],
        )
        state = make_state(QUERY)
        state.gathered_knowledge.append(chunk(text=RELEVANT))
        events = await _run(loop, state, make_env(_sources()))
        assert _actions(events) == []
        assert loop.stop_reason == "time budget reached"
        assert _answer(events).endswith("The answer [1].")


class TestFollowUps:
    async def test_plans_and_searches_with_the_earlier_question(self):
        analyzer = FakeAnalyzer(fail=True)
        llm = ScriptedLLM(agent_reason=None, agent_evaluate={"confidence": 0.9})
        state = make_state(
            "Which is fastest?",
            context_query="Previous research context:\nUser: Kafka vs RabbitMQ?\n\nFollow-up question: Which is fastest?",
            focus_query="Kafka vs RabbitMQ? Which is fastest?",
            max_iterations=2,
        )
        wiki = FakeAdapter("wikipedia", text="Kafka is fastest; RabbitMQ is close.")
        await _run(_loop(llm=llm, analyzer=analyzer), state, make_env([wiki]))
        assert analyzer.calls == [state.context_query]
        assert wiki.calls[0] == "Kafka vs RabbitMQ? Which is fastest?"
        reason = llm.calls_for("agent_reason")[0]["prompt"]
        assert "User: Kafka vs RabbitMQ?" in reason
        assert (
            "User: Kafka vs RabbitMQ?" in llm.calls_for("agent_evaluate")[0]["prompt"]
        )

    async def test_fills_gaps_with_key_terms_not_sentences(self):
        gap = "The evidence does not compare PostgreSQL vacuum costs under heavy write load"
        llm = ScriptedLLM(agent_evaluate={"confidence": 0.5, "gaps": [gap]})
        state = make_state(QUERY, max_iterations=4)
        env = make_env([FakeAdapter("wikipedia", text=RELEVANT, per_query=3)])
        await _run(_loop(llm=llm), state, env)
        searched = state.unique_queries()
        assert gap.lower() not in searched
        assert any(q.startswith("postgresql vacuum") for q in searched)


def test_gap_query():
    from app.agents.react_loop import gap_query

    assert gap_query("No evidence yet about vacuum") == "vacuum"
    assert (
        gap_query("postgresql vacuum write overhead")
        == "postgresql vacuum write overhead"
    )
    assert (
        gap_query(
            "The evidence does not compare PostgreSQL vacuum costs under heavy write load"
        )
        == "postgresql vacuum costs heavy"
    )
