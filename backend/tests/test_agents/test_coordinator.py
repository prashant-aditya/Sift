"""The coordinator (CP-4.4.4, CP-4.4.6): routing, parallel specialists,
merging, fact-checking, timeouts and graceful degradation."""

from __future__ import annotations

import asyncio
from typing import Any, Optional
from uuid import uuid4

import pytest

from app.agents.coordinator import (
    CeleryDispatcher,
    LocalDispatcher,
    ResearchCoordinator,
    RoutingDecision,
    SourceTally,
    perspectives_note,
    route_by_keywords,
)
from app.agents.specialists import (
    AcademicAgent,
    FactCheckAgent,
    PractitionerAgent,
    SpecialistOutcome,
    SpecialistRequest,
    failed_outcome,
)
from app.agents.state import AgentEvent, AgentFindings, VerificationResult
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeAnalyzer,
    FakeSynth,
    HangingLLM,
    ScriptedLLM,
    chunk,
    env_for,
    make_deps,
    make_state,
)

COMPARE = "Kafka vs RabbitMQ for event streaming: which is better?"
PAPER = (
    "Benchmarks in the paper show Kafka sustains 2 million messages per second "
    "with partitioned logs, while RabbitMQ peaks lower."
)
FORUM = (
    "In production we found RabbitMQ easier to operate for small queues, but "
    "Kafka handled our event streaming load of 500k messages per second."
)


def _adapters() -> list[FakeAdapter]:
    return [
        FakeAdapter("arxiv", text=PAPER),
        FakeAdapter("wikipedia", text=PAPER),
        FakeAdapter("hackernews", text=FORUM),
        FakeAdapter("duckduckgo", text=FORUM),
    ]


def _judge(prompt: str) -> dict[str, Any]:
    academic = "(arxiv" in prompt or "(wikipedia" in prompt
    return {
        "confidence": 0.82 if academic else 0.7,
        "addresses_question": True,
        "sources_agree": "agree",
        "contradictions": [],
        "gaps": [],
        "key_claims": (
            ["Kafka sustains 2 million messages per second in benchmarks."]
            if academic
            else ["RabbitMQ is easier to operate for small queues."]
        ),
    }


def _llm(kind: str = "comparison", **extra: Any) -> ScriptedLLM:
    script: dict[str, Any] = {
        "agent_route": {"kind": kind, "reason": "It compares two brokers."},
        "agent_evaluate": _judge,
        "agent_verify": {"verdict": "supported", "note": "Benchmarks agree."},
    }
    script.update(extra)
    return ScriptedLLM(**script)


def _coordinator(deps, **kwargs: Any) -> ResearchCoordinator:
    kwargs.setdefault("specialist_timeout_s", 5.0)
    return ResearchCoordinator(deps=deps, **kwargs)


async def _collect(coordinator: ResearchCoordinator, state, env) -> list[AgentEvent]:
    return [e async for e in coordinator.run(state, env)]


class TestRouting:
    @pytest.mark.parametrize(
        ("question", "kind"),
        [
            ("Kafka vs RabbitMQ for streaming", "comparison"),
            ("What are the trade-offs of B-trees and LSM trees?", "comparison"),
            ("Should I use Redis or Memcached?", "comparison"),
            ("How do I configure PgBouncer for 10k connections?", "implementation"),
            ("Deploying Kafka on Kubernetes in production", "implementation"),
            ("What does research show about the CAP theorem?", "theory"),
            ("Why does quicksort have O(n log n) average complexity?", "theory"),
            ("What is MVCC?", "simple"),
            ("How does TLS session resumption work?", "simple"),
        ],
    )
    def test_keywords(self, question, kind):
        assert route_by_keywords(question)[0] == kind

    async def test_the_model_decides_when_it_can(self):
        llm = _llm("theory")
        coordinator = _coordinator(make_deps([], llm=llm))
        decision = await coordinator.route(make_state("What is MVCC?"))
        assert decision.kind == "theory" and decision.agents == ["academic"]
        assert decision.decided_by == "model"
        assert decision.reasoning.startswith("It compares two brokers.")
        assert "the academic agent" in decision.reasoning
        call = llm.calls_for("agent_route")[0]
        assert call["temperature"] == 0.0 and "What is MVCC?" in call["prompt"]

    @pytest.mark.parametrize("reply", [None, {"kind": "poetry"}, RuntimeError("down")])
    async def test_keywords_decide_when_the_model_cannot(self, reply):
        coordinator = _coordinator(make_deps([], llm=ScriptedLLM(agent_route=reply)))
        decision = await coordinator.route(make_state(COMPARE))
        assert decision.kind == "comparison" and decision.decided_by == "keywords"
        assert decision.agents == ["academic", "practitioner"]

    async def test_a_hung_routing_call_routes_by_keywords(self, short_model_calls):
        coordinator = _coordinator(make_deps([], llm=HangingLLM("agent_route")))
        decision = await coordinator.route(make_state(COMPARE))
        assert decision.kind == "comparison" and decision.decided_by == "keywords"

    async def test_multi_agent_can_be_switched_off(self):
        coordinator = _coordinator(make_deps([], llm=_llm()), multi_agent=False)
        decision = await coordinator.route(make_state(COMPARE))
        assert decision.mode == "single" and decision.agents == []

    def test_dispatched_lists_the_fact_check_for_teams(self):
        team = RoutingDecision(
            kind="comparison", agents=["academic", "practitioner"], reasoning="x"
        )
        assert [d["agent"] for d in team.dispatched] == [
            "academic",
            "practitioner",
            "factcheck",
        ]
        alone = RoutingDecision(kind="simple", reasoning="x")
        assert [d["agent"] for d in alone.dispatched] == ["coordinator"]
        assert all(d["reason"] for d in team.dispatched + alone.dispatched)

    async def test_follow_ups_route_on_the_latest_question(self):
        llm = _llm("simple")
        coordinator = _coordinator(make_deps([], llm=llm))
        state = make_state(
            "Which has the strongest evidence?",
            context_query="Previous research context: ...",
            focus_query="Kafka vs RabbitMQ Which has the strongest evidence?",
        )
        await coordinator.route(state)
        prompt = llm.calls_for("agent_route")[0]["prompt"]
        assert "Question: Which has the strongest evidence?" in prompt
        assert "Kafka vs RabbitMQ" in prompt


class TestTeamRun:
    async def test_dispatches_both_specialists_then_fact_checks(self):
        synth = FakeSynth(("Kafka ", "is faster [1]."))
        deps = make_deps(_adapters(), llm=_llm(), synth=synth)
        coordinator = _coordinator(deps)
        state = make_state(COMPARE)
        events = await _collect(coordinator, state, env_for(deps))

        agents_seen = {e.data.get("agent") for e in events if e.type == "thinking"}
        assert agents_seen == {"coordinator", "academic", "practitioner", "factcheck"}
        dispatch = next(e for e in events if e.type == "action")
        assert dispatch.data["agent"] == "coordinator"
        assert dispatch.data["action"] == "dispatch"
        assert [a["agent"] for a in dispatch.data["agents"]] == [
            "academic",
            "practitioner",
            "factcheck",
        ]
        # Specialists search their preferred sources.
        searched = {
            e.data["agent"]: set(e.data.get("sources") or [])
            for e in events
            if e.type == "action" and e.data.get("action") == "search"
        }
        assert searched["academic"] <= {"arxiv", "wikipedia"}
        assert searched["practitioner"] <= {"hackernews", "duckduckgo"}
        # Fact-check verifies one claim from each researcher.
        checks = [
            e.data
            for e in events
            if e.type == "action" and e.data["agent"] == "factcheck"
        ]
        assert {c["from_agent"] for c in checks} == {"academic", "practitioner"}
        # The answer comes last, after the coordinator's verdict.
        types = [e.type for e in events]
        final = max(
            i
            for i, e in enumerate(events)
            if e.type == "evaluation" and e.data["agent"] == "coordinator"
        )
        assert final < types.index("token")
        assert "".join(e.data["content"] for e in events if e.type == "token") == (
            "Kafka is faster [1]."
        )
        assert coordinator.mode == "multi"
        assert set(coordinator.outcomes) == {"academic", "practitioner", "factcheck"}

    async def test_the_answer_attributes_each_perspective(self):
        synth = FakeSynth()
        deps = make_deps(_adapters(), llm=_llm(), synth=synth)
        coordinator = _coordinator(deps)
        state = make_state(COMPARE)
        await _collect(coordinator, state, env_for(deps))
        notes = synth.notes[0]
        assert "Academic agent (arxiv, wikipedia)" in notes
        assert "Practitioner agent (duckduckgo, hackernews)" in notes
        assert "Kafka sustains 2 million messages per second" in notes
        assert "Fact-check:" in notes and "was supported" in notes
        assert "attribute each view" in notes
        # One answer from everyone's evidence.
        assert {c.source_name for c in state.gathered_knowledge} == {
            "arxiv",
            "wikipedia",
            "hackernews",
            "duckduckgo",
        }
        assert deps.retriever.calls[-1]["n"] == len(state.gathered_knowledge)

    async def test_merges_source_totals_across_agents(self):
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps)
        events = await _collect(coordinator, make_state(COMPARE), env_for(deps))
        # Every source event carries the run's total for that source.
        last: dict[str, int] = {}
        for e in events:
            if e.type == "source_complete":
                name = e.data["source"]
                assert e.data["results_count"] >= last.get(name, 0)
                last[name] = e.data["results_count"]
        stats = coordinator.source_stats
        assert set(stats) >= {"arxiv", "wikipedia", "hackernews", "duckduckgo"}
        assert coordinator.results_total == sum(
            o.results_total for o in coordinator.outcomes.values()
        )

    async def test_confidence_weighs_the_fact_check(self):
        llm = _llm(agent_verify={"verdict": "contradicted", "note": "No."})
        deps = make_deps(_adapters(), llm=llm)
        coordinator = _coordinator(deps)
        await _collect(coordinator, make_state(COMPARE), env_for(deps))
        researchers = [coordinator.outcomes[a] for a in ("academic", "practitioner")]
        average = sum(o.findings.confidence for o in researchers) / 2
        assert coordinator.outcomes["factcheck"].findings.confidence == 0.0
        assert coordinator.confidence == pytest.approx(0.7 * average, abs=0.002)
        assert coordinator.outcomes["factcheck"].findings.contradictions_found

    async def test_a_single_specialist_is_not_fact_checked(self):
        deps = make_deps(_adapters(), llm=_llm("theory"))
        coordinator = _coordinator(deps)
        events = await _collect(
            coordinator, make_state("CAP theorem proof"), env_for(deps)
        )
        assert set(coordinator.outcomes) == {"academic"}
        assert not any(e.data.get("agent") == "factcheck" for e in events)
        assert coordinator.summary()["agents"] == ["academic"]

    async def test_follow_ups_give_specialists_the_sessions_passages(self):
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps)
        seed = chunk("wikipedia", "Earlier: Kafka keeps an ordered log per partition.")
        state = make_state(
            COMPARE, gathered_knowledge=[seed], prior_count=1, focus_query=COMPARE
        )
        await _collect(coordinator, state, env_for(deps))
        for agent in ("academic", "practitioner"):
            # Seeds aren't handed back as new evidence...
            assert seed.chunk_id not in {
                c.chunk_id for c in coordinator.outcomes[agent].chunks
            }
        # ...but stay in the answer's evidence.
        assert seed.chunk_id in {c.chunk_id for c in state.gathered_knowledge}

    async def test_summary_audit_and_traces(self):
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps)
        await _collect(coordinator, make_state(COMPARE), env_for(deps))
        summary = coordinator.summary()
        assert summary["mode"] == "multi"
        assert summary["agents"] == ["academic", "practitioner", "factcheck"]
        assert summary["iterations"] == 1 + sum(
            o.findings.iterations for o in coordinator.outcomes.values()
        )
        assert "dispatch" in summary["tools_used"] and "verify" in summary["tools_used"]
        audit = coordinator.audit()
        assert audit["mode"] == "multi" and audit["route"] == "comparison"
        assert audit["routed_by"] == "model" and audit["dispatcher"] == "in-process"
        assert set(audit["team"]) == {"academic", "practitioner", "factcheck"}

        citations = [
            {"id": i + 1, "url": rc.chunk.source_url}
            for i, rc in enumerate(coordinator.relevant)
        ]
        rows = coordinator.trace_rows(citations)
        assert [r["agent_type"] for r in rows] == [
            "coordinator",
            "academic",
            "practitioner",
            "factcheck",
        ]
        head = rows[0]
        assert head["iterations"][0]["action"]["type"] == "dispatch"
        assert head["details"]["dispatched"][0]["agent"] == "academic"
        assert head["details"]["mode"] == "multi"
        academic = rows[1]
        assert academic["total_iterations"] == len(academic["iterations"]) >= 1
        assert academic["details"]["findings"]["key_claims"]
        assert any(i["citation_ids"] for i in academic["iterations"])


class TestDegradation:
    async def test_a_slow_specialist_is_left_out(self, monkeypatch):
        original = PractitionerAgent.run

        async def stuck(self, request, deps, emit):
            await asyncio.sleep(10)
            return await original(self, request, deps, emit)  # pragma: no cover

        monkeypatch.setattr(PractitionerAgent, "run", stuck)
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps, specialist_timeout_s=0.5)
        events = await _collect(coordinator, make_state(COMPARE), env_for(deps))
        practitioner = coordinator.outcomes["practitioner"]
        assert practitioner.findings.error == "timed out"
        assert coordinator.outcomes["academic"].chunks
        done = next(
            e
            for e in events
            if e.type == "action_complete" and e.data["agent"] == "coordinator"
        )
        assert "Practitioner: timed out" in done.data["summary"]
        assert any(e.type == "token" for e in events)
        row = next(
            r for r in coordinator.trace_rows([]) if r["agent_type"] == "practitioner"
        )
        assert row["details"]["error"] == "timed out" and row["iterations"] == []

    async def test_a_crashing_specialist_is_left_out(self, monkeypatch):
        async def crash(self, request, deps, emit):
            raise RuntimeError("boom")

        monkeypatch.setattr(AcademicAgent, "run", crash)
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps)
        await _collect(coordinator, make_state(COMPARE), env_for(deps))
        assert (
            coordinator.outcomes["academic"].findings.error == "failed (RuntimeError)"
        )
        assert coordinator.relevant

    async def test_researches_itself_when_no_specialist_found_anything(
        self, monkeypatch
    ):
        async def nothing(self, request, deps, emit):
            return failed_outcome(self.agent_type, "failed (Nothing)")

        monkeypatch.setattr(AcademicAgent, "run", nothing)
        monkeypatch.setattr(PractitionerAgent, "run", nothing)
        synth = FakeSynth(("Direct ", "answer."))
        deps = make_deps(_adapters(), llm=_llm(), synth=synth)
        coordinator = _coordinator(deps)
        state = make_state(COMPARE)
        events = await _collect(coordinator, state, env_for(deps))
        fallback = [
            e
            for e in events
            if e.type == "thinking"
            and e.data["agent"] == "coordinator"
            and e.data["iteration"] == 2
        ]
        assert fallback and "myself" in fallback[0].data["reasoning"]
        assert coordinator.audit()["fell_back"] is True
        assert "".join(e.data["content"] for e in events if e.type == "token") == (
            "Direct answer."
        )
        assert coordinator.relevant
        # The coordinator's own steps follow its dispatch step.
        assert state.completed_steps[0].step.action == "dispatch"
        assert len(state.completed_steps) > 1

    async def test_a_failing_fact_check_is_left_out(self, monkeypatch):
        async def crash(self, *args, **kwargs):
            raise RuntimeError("checker down")

        monkeypatch.setattr(FactCheckAgent, "run", crash)
        deps = make_deps(_adapters(), llm=_llm())
        coordinator = _coordinator(deps)
        events = await _collect(coordinator, make_state(COMPARE), env_for(deps))
        assert coordinator.outcomes["factcheck"].findings.error.startswith("failed")
        assert any(e.type == "token" for e in events)


class TestSingleAgent:
    async def test_simple_questions_take_the_fast_path(self):
        deps = make_deps(
            _adapters(), llm=_llm("simple"), analyzer=FakeAnalyzer(["kafka log"])
        )
        coordinator = _coordinator(deps)
        events = await _collect(
            coordinator, make_state("What is Kafka?"), env_for(deps)
        )
        assert {e.data.get("agent") for e in events if e.type == "thinking"} == {
            "coordinator"
        }
        assert not any(e.data.get("action") == "dispatch" for e in events)
        assert coordinator.mode == "single" and coordinator.outcomes == {}
        assert coordinator.summary()["agents"] == ["coordinator"]
        rows = coordinator.trace_rows([])
        assert [r["agent_type"] for r in rows] == ["coordinator"]
        assert rows[0]["details"]["dispatched"][0]["agent"] == "coordinator"
        assert coordinator.audit()["dispatcher"] is None


class TestSourceTally:
    def test_totals_per_source_across_agents(self):
        tally = SourceTally()
        tally.update("academic", "wikipedia", {"results": 3, "latency_ms": 200})
        tally.update("practitioner", "wikipedia", {"results": 2, "latency_ms": 500})
        tally.update("academic", "arxiv", {"results": 0, "error": "timed out"})
        merged = tally.merged()
        assert merged["wikipedia"] == {"results": 5, "latency_ms": 500, "error": None}
        assert merged["arxiv"]["error"] == "timed out"
        tally.update("practitioner", "arxiv", {"results": 1})
        assert tally.merged()["arxiv"]["error"] is None

    def test_reads_source_events(self):
        tally = SourceTally()
        assert tally.update_from_event("x", AgentEvent(type="source_complete")) is None
        tally.update_from_event(
            "academic",
            AgentEvent(type="source_error", data={"source": "arxiv", "error": "429"}),
        )
        assert tally.merged()["arxiv"]["error"] == "429"


class TestPerspectivesNote:
    def _outcome(self, agent, claims, sources=("arxiv",), error=None):
        return SpecialistOutcome(
            agent=agent,
            findings=AgentFindings(
                agent=agent, key_claims=claims, sources_used=list(sources), error=error
            ),
        )

    def test_lists_each_agents_claims_and_the_checks(self):
        checked = SpecialistOutcome(
            agent="factcheck",
            findings=AgentFindings(agent="factcheck"),
            verifications=[
                VerificationResult(claim="A is fast", verdict="contradicted", note="B")
            ],
        )
        note = perspectives_note(
            [
                self._outcome("academic", ["A is fast"]),
                self._outcome("practitioner", []),
            ],
            checked,
        )
        assert "- Academic agent (arxiv): A is fast" in note
        assert "Practitioner agent" not in note
        assert '- Fact-check: "A is fast" was contradicted (B)' in note

    def test_empty_without_findings(self):
        failed = self._outcome("academic", ["x"], error="timed out")
        assert perspectives_note([failed], None) == ""


class TestLocalDispatcher:
    async def test_streams_events_then_one_outcome_per_agent(self):
        deps = make_deps(_adapters(), llm=_llm())
        request = SpecialistRequest(session_id=str(uuid4()), query=COMPARE)
        items = [
            item
            async for item in LocalDispatcher(deps).dispatch(
                [("academic", request), ("practitioner", request)], timeout_s=5
            )
        ]
        outcomes = [i for i in items if i[0] == "outcome"]
        assert sorted(i[1] for i in outcomes) == ["academic", "practitioner"]
        assert items[-1][0] == "outcome"
        assert any(i[0] == "event" and i[1] == "academic" for i in items)


# ---------------------------------------------------------------------------
# Celery dispatch (fake Celery and Redis)
# ---------------------------------------------------------------------------


class _Result:
    def __init__(self, task_id: str) -> None:
        self.id = task_id


class FakeCelery:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[dict[str, Any]] = []
        self.revoked: list[str] = []
        self._fail = fail
        celery = self

        class _Control:
            def revoke(self, task_id):
                celery.revoked.append(task_id)

        self.control = _Control()

    def send_task(self, name, kwargs, queue):
        if self._fail:
            raise ConnectionError("broker down")
        self.sent.append({"name": name, "kwargs": kwargs, "queue": queue})
        return _Result(f"task-{len(self.sent)}")


class FakeSubscription:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self.closed = False

    async def get(self, timeout: float) -> Optional[dict[str, Any]]:
        try:
            return await asyncio.wait_for(self.queue.get(), timeout)
        except asyncio.TimeoutError:
            return None

    async def close(self) -> None:
        self.closed = True


class FakeRelay:
    def __init__(self, *, fail: bool = False) -> None:
        self.sub = FakeSubscription()
        self._fail = fail

    async def open(self, run_id: str) -> FakeSubscription:
        if self._fail:
            raise ConnectionError("redis down")
        self.sub.run_id = run_id  # type: ignore[attr-defined]
        return self.sub


def _outcome_json(agent: str) -> dict[str, Any]:
    return SpecialistOutcome(
        agent=agent,  # type: ignore[arg-type]
        findings=AgentFindings(agent=agent, key_claims=["c"], confidence=0.8),  # type: ignore[arg-type]
        chunks=[chunk("arxiv", f"{agent} evidence about Kafka throughput.")],
    ).to_json()


class TestCeleryDispatcher:
    def _dispatcher(self, celery, relay, deps=None, **kwargs):
        deps = deps or make_deps(_adapters(), llm=_llm())
        kwargs.setdefault("start_timeout_s", 5.0)
        kwargs.setdefault("poll_s", 0.01)
        return CeleryDispatcher(celery, relay, LocalDispatcher(deps), **kwargs)

    async def test_queues_tasks_and_relays_their_reports(self):
        celery, relay = FakeCelery(), FakeRelay()
        request = SpecialistRequest(
            session_id="s", query=COMPARE, seed_chunks=[chunk()]
        )
        dispatcher = self._dispatcher(celery, relay)

        async def worker():
            await asyncio.sleep(0.05)
            for agent in ("academic", "practitioner"):
                await relay.sub.queue.put({"kind": "started", "agent": agent})
                await relay.sub.queue.put(
                    {
                        "kind": "event",
                        "agent": agent,
                        "event": {"type": "thinking", "data": {"agent": agent}},
                    }
                )
            await relay.sub.queue.put({"kind": "bogus", "agent": "academic"})
            await relay.sub.queue.put({"kind": "event", "agent": "stranger"})
            await relay.sub.queue.put(
                {
                    "kind": "done",
                    "agent": "academic",
                    "outcome": _outcome_json("academic"),
                }
            )
            await relay.sub.queue.put(
                {"kind": "done", "agent": "practitioner", "error": "failed (X)"}
            )

        task = asyncio.create_task(worker())
        items = [
            item
            async for item in dispatcher.dispatch(
                [("academic", request), ("practitioner", request)], timeout_s=5
            )
        ]
        await task
        assert [s["queue"] for s in celery.sent] == ["agents", "agents"]
        sent = celery.sent[0]["kwargs"]
        assert sent["agent_type"] == "academic" and sent["run_id"] == relay.sub.run_id
        assert "embedding" not in sent["request"]["seed_chunks"][0]
        assert [i[1] for i in items if i[0] == "event"] == ["academic", "practitioner"]
        outcomes = {i[1]: i[2] for i in items if i[0] == "outcome"}
        assert outcomes["academic"].findings.confidence == 0.8
        assert outcomes["practitioner"].findings.error == "failed (X)"
        assert relay.sub.closed and celery.revoked == []

    async def test_runs_in_process_when_no_worker_starts_the_task(self):
        celery, relay = FakeCelery(), FakeRelay()
        dispatcher = self._dispatcher(celery, relay, start_timeout_s=0.05)
        request = SpecialistRequest(session_id=str(uuid4()), query=COMPARE)
        items = [
            item
            async for item in dispatcher.dispatch([("academic", request)], timeout_s=5)
        ]
        assert celery.revoked == ["task-1"]
        outcome = next(i[2] for i in items if i[0] == "outcome")
        assert outcome.chunks and outcome.findings.error is None

    async def test_times_out_an_agent_that_never_finishes(self):
        celery, relay = FakeCelery(), FakeRelay()
        dispatcher = self._dispatcher(celery, relay)
        await relay.sub.queue.put({"kind": "started", "agent": "academic"})
        request = SpecialistRequest(session_id="s", query=COMPARE)
        dispatcher_items = dispatcher.dispatch([("academic", request)], timeout_s=-4.9)
        items = [item async for item in dispatcher_items]
        assert items[-1][2].findings.error == "timed out"
        assert celery.revoked == ["task-1"]

    @pytest.mark.parametrize("broken", ["relay", "broker"])
    async def test_runs_in_process_when_celery_or_redis_is_down(self, broken):
        celery = FakeCelery(fail=broken == "broker")
        relay = FakeRelay(fail=broken == "relay")
        dispatcher = self._dispatcher(celery, relay)
        request = SpecialistRequest(session_id=str(uuid4()), query=COMPARE)
        items = [
            item
            async for item in dispatcher.dispatch([("academic", request)], timeout_s=5)
        ]
        outcome = next(i[2] for i in items if i[0] == "outcome")
        assert outcome.chunks


class TestFactCheckAgent:
    def test_takes_claims_from_each_agent_in_turn(self):
        findings = [
            AgentFindings(agent="academic", key_claims=["A1", "A2", "A3"]),
            AgentFindings(agent="practitioner", key_claims=["P1", "a1."]),
        ]
        assert FactCheckAgent.claims_to_check(findings) == [
            ("academic", "A1"),
            ("practitioner", "P1"),
            ("academic", "A2"),
        ]
        assert FactCheckAgent.claims_to_check([]) == []

    async def test_checks_every_claim_and_scores_them(self):
        def verdict(prompt: str) -> dict[str, Any]:
            if "Claim: Kafka" in prompt:
                return {"verdict": "supported", "note": "ok"}
            return {"verdict": "unclear", "note": "thin"}

        deps = make_deps(_adapters(), llm=ScriptedLLM(agent_verify=verdict))
        env = env_for(deps)
        state = make_state(COMPARE, gathered_knowledge=[chunk("arxiv", PAPER)])
        emitted: list[AgentEvent] = []

        async def emit(event: AgentEvent) -> None:
            emitted.append(event)

        outcome = await FactCheckAgent().run(
            [("academic", "Kafka is fast."), ("practitioner", "RabbitMQ is simple.")],
            state,
            env,
            emit,
        )
        assert outcome.findings.confidence == 0.75  # (1 + 0.5) / 2
        assert outcome.findings.key_claims == ["Kafka is fast."]
        assert outcome.findings.gaps_identified == ["RabbitMQ is simple."]
        assert [s.iteration for s in outcome.steps] == [0, 1]
        assert outcome.tools_used == ["verify"]
        kinds = [e.type for e in emitted]
        assert kinds.count("thinking") == 2 and kinds.count("evaluation") == 2
        assert emitted[-1].data["decision"] == "synthesize"
        assert all(e.data["agent"] == "factcheck" for e in emitted if "agent" in e.data)
