"""CP-4.1.1 / CP-4.1.2: agent state, the audit trail and SSE events."""

from __future__ import annotations

import json
from uuid import uuid4

from app.agents.state import (
    AgentEvent,
    AgentState,
    AgentStep,
    CompletedStep,
    VerificationResult,
)
from tests.test_agents.fakes import chunk, make_state


def _worked_state() -> AgentState:
    state = make_state(user_id=uuid4(), max_iterations=6)
    state.sub_queries_generated = ["postgresql mvcc", "mvcc vacuum"]
    state.record_search("wikipedia", "postgresql mvcc")
    state.record_search("arxiv", "postgresql mvcc")
    state.record_search("wikipedia", "MVCC vacuum")
    state.gathered_knowledge = [
        chunk("wikipedia", "PostgreSQL MVCC keeps row versions."),
        chunk("arxiv", "Snapshot isolation in PostgreSQL."),
    ]
    state.verification_results = [
        VerificationResult(claim="MVCC avoids read locks", verdict="supported")
    ]
    state.completed_steps = [
        CompletedStep(
            iteration=0,
            step=AgentStep(action="decompose", reasoning="split it"),
            summary="Split into 2 sub-questions",
            results_count=2,
        ),
        CompletedStep(
            iteration=1,
            step=AgentStep(action="search", params={"queries": ["postgresql mvcc"]}),
            summary="Searched: 4 new results",
            results_count=4,
            source_urls=["https://wikipedia.example/a"],
        ),
    ]
    state.iteration = 2
    state.confidence = 0.62
    return state


class TestAgentState:
    def test_round_trips_through_json(self):
        state = _worked_state()
        restored = AgentState.model_validate_json(state.model_dump_json())
        assert restored == state
        assert restored.gathered_knowledge[0].text.startswith("PostgreSQL MVCC")

    def test_records_each_search_once_ignoring_case(self):
        state = make_state()
        state.record_search("wikipedia", "PostgreSQL MVCC")
        state.record_search("wikipedia", "postgresql mvcc ")
        state.record_search("arxiv", "postgresql mvcc")
        assert state.sources_searched == {
            "wikipedia": ["PostgreSQL MVCC"],
            "arxiv": ["postgresql mvcc"],
        }
        assert state.searched_with("wikipedia", "POSTGRESQL MVCC")
        assert not state.searched_with("hackernews", "postgresql mvcc")
        assert state.unique_queries() == ["postgresql mvcc"]

    def test_counts_iterations_left_and_terminal_states(self):
        state = make_state(max_iterations=3)
        assert state.iterations_left == 3 and not state.is_terminal
        state.iteration = 5
        assert state.iterations_left == 0
        state.status = "stuck"
        assert state.is_terminal

    def test_knows_its_sources_urls_and_tools(self):
        state = _worked_state()
        assert state.source_names() == {"wikipedia", "arxiv"}
        assert len(state.known_urls()) == 2
        assert state.tools_used() == ["decompose", "search"]

    def test_summary_tells_the_model_where_it_stands(self):
        summary = _worked_state().summary()
        assert "Iteration: 3 of 6 (4 left, including this one)" in summary
        assert "Confidence so far: 0.62" in summary
        assert '- wikipedia: "postgresql mvcc"; "MVCC vacuum"' in summary
        assert "Evidence: 2 passages from 2 sources" in summary
        assert 'Checked claim "MVCC avoids read locks": supported' in summary
        assert "2. search: Searched: 4 new results" in summary

    def test_summary_of_a_fresh_state(self):
        summary = make_state().summary()
        assert "Searched: nothing yet" in summary
        assert "Evidence: 0 passages from 0 sources" in summary

    def test_summary_lists_a_bounded_number_of_titles(self):
        state = make_state()
        state.gathered_knowledge = [
            chunk("wikipedia", f"text {i}", title=f"Title {i}") for i in range(30)
        ]
        state.recalled_count = 2
        summary = state.summary(max_titles=5)
        assert summary.count("[wikipedia] Title") == 5
        assert "2 recalled from past research" in summary

    def test_audit_keeps_steps_but_not_evidence_text(self):
        audit = _worked_state().audit()
        json.dumps(audit)  # stored in a JSON column
        assert audit["iterations"] == 2
        assert audit["confidence"] == 0.62
        assert audit["tools_used"] == ["decompose", "search"]
        assert [s["step"]["action"] for s in audit["steps"]] == ["decompose", "search"]
        assert audit["verifications"][0]["verdict"] == "supported"
        assert "row versions" not in json.dumps(audit)


class TestAgentEvent:
    def test_maps_to_the_client_event_names(self):
        names = {
            t: AgentEvent(type=t).sse_name
            for t in ("thinking", "action", "action_complete", "evaluation", "token")
        }
        assert names == {
            "thinking": "agent_thinking",
            "action": "agent_action",
            "action_complete": "agent_action_complete",
            "evaluation": "agent_evaluation",
            "token": "token",
        }

    def test_serializes_for_sse(self):
        event = AgentEvent(
            type="thinking", data={"agent": "coordinator", "reasoning": "Plan"}
        )
        sse = event.to_sse()
        assert sse["event"] == "agent_thinking"
        assert json.loads(sse["data"]) == {"agent": "coordinator", "reasoning": "Plan"}


class TestFollowUps:
    def test_topic_is_the_focus_when_there_is_one(self):
        assert make_state().topic == "How does PostgreSQL MVCC work?"
        state = make_state(
            "Which is fastest?", focus_query="Kafka vs RabbitMQ? Which is fastest?"
        )
        assert state.topic == "Kafka vs RabbitMQ? Which is fastest?"

    def test_the_model_reads_the_question_with_its_context(self):
        assert make_state().question_for_model() == "How does PostgreSQL MVCC work?"
        context = (
            "Previous research context:\n" + "x" * 5000 + "\n\nFollow-up question: Why?"
        )
        text = make_state("Why?", context_query=context).question_for_model(100)
        assert text.startswith("…") and text.endswith("Follow-up question: Why?")
        assert len(text) == 101

    def test_summary_and_audit_count_earlier_passages(self):
        state = make_state(prior_count=4)
        assert "4 from earlier in this session" in state.summary()
        assert state.audit()["prior_passages"] == 4
