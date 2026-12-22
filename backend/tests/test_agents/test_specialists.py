"""Specialist agents (CP-4.4.1–4.4.3, CP-4.4.5): their focus and sources,
what they report, and their findings."""

from __future__ import annotations

from uuid import uuid4

from app.agents.evaluator import AgentEvaluator
from app.agents.react_loop import ReActLoop, claims_from_passages
from app.agents.specialists import (
    ACADEMIC,
    FACTCHECK,
    PRACTITIONER,
    AcademicAgent,
    PractitionerAgent,
    SpecialistRequest,
    failed_outcome,
    specialist_for,
)
from app.agents.specialists.base import RELAYED_EVENTS
from app.agents.state import AgentEvent, AgentFindings
from app.agents.tools import AgentToolRegistry
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeAnalyzer,
    FakeRetriever,
    FakeSynth,
    ScriptedLLM,
    chunk,
    make_deps,
    make_env,
    make_state,
)

TEXT = (
    "Raft elects a leader with randomized election timeouts of 150 to 300 ms, "
    "which keeps split votes rare in practice."
)


def _adapters() -> list[FakeAdapter]:
    return [
        FakeAdapter(n, text=TEXT)
        for n in ("arxiv", "wikipedia", "hackernews", "reddit", "duckduckgo")
    ]


async def _run(agent, request, deps):
    events: list[AgentEvent] = []

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    outcome = await agent.run(request, deps, emit)
    return outcome, events


class TestProfiles:
    def test_each_specialist_has_its_focus_and_sources(self):
        assert ACADEMIC.preferred_sources == ("arxiv", "wikipedia")
        assert "methodology" in ACADEMIC.extracts
        assert {"reddit", "hackernews", "duckduckgo"} <= set(
            PRACTITIONER.preferred_sources
        )
        assert "production" in PRACTITIONER.extracts
        assert FACTCHECK.preferred_sources == ()  # any source
        assert "verify" in FACTCHECK.focus

    def test_lookup(self):
        assert isinstance(specialist_for("academic"), AcademicAgent)
        assert isinstance(specialist_for("practitioner"), PractitionerAgent)
        try:
            specialist_for("factcheck")
        except ValueError as exc:
            assert "Unknown specialist" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("factcheck is not a research specialist")


class TestRun:
    async def test_the_academic_agent_searches_papers_and_reference_works(self):
        deps = make_deps(_adapters(), analyzer=FakeAnalyzer(["raft election"]))
        request = SpecialistRequest(
            session_id=str(uuid4()), query="How does Raft work?"
        )
        outcome, events = await _run(AcademicAgent(), request, deps)
        searched = {
            a.name
            for a in deps.source_registry.get_available()
            if a.calls  # type: ignore[attr-defined]
        }
        assert searched == {"arxiv", "wikipedia"}
        assert outcome.agent == "academic"
        assert outcome.findings.sources_used == ["arxiv", "wikipedia"]
        assert outcome.chunks and outcome.results_total == len(outcome.chunks)
        assert outcome.tools_used[0] == "decompose"
        assert outcome.duration_ms >= 0

    async def test_the_practitioner_agent_searches_forums(self):
        deps = make_deps(_adapters())
        request = SpecialistRequest(
            session_id=str(uuid4()), query="Running Raft in prod"
        )
        outcome, _ = await _run(PractitionerAgent(), request, deps)
        assert set(outcome.findings.sources_used) == {
            "hackernews",
            "reddit",
            "duckduckgo",
        }

    async def test_the_users_source_choice_wins(self):
        deps = make_deps(_adapters())
        request = SpecialistRequest(
            session_id=str(uuid4()), query="Raft", allowed_sources=["hackernews"]
        )
        outcome, _ = await _run(AcademicAgent(), request, deps)
        assert outcome.findings.sources_used == ["hackernews"]

    async def test_only_steps_and_sources_are_reported(self):
        deps = make_deps(_adapters(), analyzer=FakeAnalyzer(["raft election"]))
        request = SpecialistRequest(
            session_id=str(uuid4()), query="How does Raft work?"
        )
        _, events = await _run(AcademicAgent(), request, deps)
        assert events and {e.type for e in events} <= RELAYED_EVENTS
        assert all(
            e.data.get("agent") == "academic" for e in events if "agent" in e.data
        )
        assert not any(e.type in ("token", "status") for e in events)

    async def test_starts_from_seed_passages_without_returning_them(self):
        deps = make_deps(_adapters())
        seed = chunk("wikipedia", "Seed: Raft has a leader.")
        request = SpecialistRequest(
            session_id=str(uuid4()), query="Raft", seed_chunks=[seed]
        )
        outcome, _ = await _run(AcademicAgent(), request, deps)
        assert seed.chunk_id not in {c.chunk_id for c in outcome.chunks}

    async def test_signed_in_runs_can_recall(self):
        class Memory:
            async def recall(self, **kwargs):
                return []

        deps = make_deps(_adapters(), memory=Memory())
        signed_in = SpecialistRequest(
            session_id=str(uuid4()), query="Raft", user_id=str(uuid4())
        )
        outcome, _ = await _run(AcademicAgent(), signed_in, deps)
        assert "recall" in outcome.tools_used
        anonymous = SpecialistRequest(session_id=str(uuid4()), query="Raft")
        outcome, _ = await _run(AcademicAgent(), anonymous, deps)
        assert "recall" not in outcome.tools_used

    async def test_the_model_writes_its_key_claims(self):
        llm = ScriptedLLM(
            agent_evaluate={
                "confidence": 0.9,
                "addresses_question": True,
                "key_claims": ["Raft uses randomized timeouts.", 7, " "],
                "contradictions": ["Timeouts vary"],
            }
        )
        deps = make_deps(_adapters(), llm=llm)
        request = SpecialistRequest(session_id=str(uuid4()), query="Raft timeouts")
        outcome, _ = await _run(AcademicAgent(), request, deps)
        assert outcome.findings.key_claims == ["Raft uses randomized timeouts."]
        assert outcome.findings.contradictions_found == ["Timeouts vary"]
        system = llm.calls_for("agent_evaluate")[0]["system"]
        assert "Prefer key claims about methodology" in system

    def test_outcomes_travel_as_json_without_embeddings(self):
        c = chunk()
        c.embedding = [0.1, 0.2]
        outcome = failed_outcome("academic", "timed out", duration_ms=5)
        outcome.chunks = [c]
        data = outcome.to_json()
        assert "embedding" not in data["chunks"][0]
        assert data["findings"]["error"] == "timed out"
        assert data["duration_ms"] == 5


class TestFindings:
    def test_findings_model(self):
        f = AgentFindings(agent="academic")
        assert f.key_claims == [] and f.confidence == 0.0 and f.error is None
        assert set(AgentFindings.model_fields) >= {
            "key_claims",
            "confidence",
            "sources_used",
            "contradictions_found",
            "gaps_identified",
        }

    def test_claims_without_a_model_come_from_the_best_passages(self):
        chunks = [
            chunk("arxiv", "Short."),
            chunk("arxiv", TEXT),
            chunk(
                "wikipedia", "Unrelated text about gardening and tomatoes in spring."
            ),
        ]
        claims = claims_from_passages("raft leader election timeouts", chunks)
        assert claims[0].startswith("Raft elects a leader")
        assert "Short." not in claims

    async def test_research_only_runs_do_not_answer(self):
        synth = FakeSynth()
        loop = ReActLoop(
            registry=AgentToolRegistry.default(),
            evaluator=AgentEvaluator(None),
            retriever=FakeRetriever(),
            synthesizer=synth,
            profile=ACADEMIC,
        )
        state = make_state("Raft", agent="academic")
        env = make_env(_adapters())
        events = [e async for e in loop.run(state, env, synthesize=False)]
        assert not any(e.type == "token" for e in events)
        assert synth.calls == [] and state.status == "complete"
        findings = loop.findings(state)
        assert findings.agent == "academic" and findings.iterations == state.iteration
        assert findings.key_claims  # from the passages (no model)

    async def test_a_specialist_that_stops_says_it_reports_back(self):
        loop = ReActLoop(
            registry=AgentToolRegistry.default(),
            evaluator=AgentEvaluator(None),
            retriever=FakeRetriever(),
            synthesizer=FakeSynth(),
            llm=ScriptedLLM(
                agent_reason={"action": "synthesize", "params": {}, "reasoning": ""}
            ),
            profile=ACADEMIC,
        )
        state = make_state("Raft", agent="academic")
        state.gathered_knowledge.append(chunk(text="Raft elects a leader by term."))
        state.confidence = 0.8
        _ = [e async for e in loop.run(state, make_env(_adapters()), synthesize=False)]
        stop = state.completed_steps[-1]
        assert stop.step.action == "synthesize"
        assert stop.summary.endswith("reporting to the coordinator")
        assert stop.step.reasoning.endswith("reporting to the coordinator.")
