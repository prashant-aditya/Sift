"""Deep research runs the ReAct agent; other depths keep the fixed pipeline."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Optional
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.agents.trace import load_turn_trace
from app.config import get_settings
from app.core.llm import LLMClient
from app.core.orchestrator import ResearchOrchestrator
from app.db.models import Base, ResearchSession, ResearchTurn, User
from app.db.session import create_sessionmaker
from app.sources.base import SourceAdapter
from app.sources.registry import SourceRegistry
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeAnalyzer,
    FakeIngestion,
    FakeRetriever,
    FakeStore,
    FakeSynth,
    ScriptedLLM,
)

QUERY = "How does PostgreSQL MVCC work?"
RELEVANT = "PostgreSQL MVCC keeps old row versions; vacuum reclaims 40% of bloat."
AGENT_EVENTS = {
    "agent_thinking",
    "agent_action",
    "agent_action_complete",
    "agent_evaluation",
}


class _Offline(SourceAdapter):
    name = "reddit"
    display_name = "Reddit"

    async def search(self, query, max_results=None):  # pragma: no cover
        raise AssertionError("an unavailable source was searched")

    def is_available(self):
        return False

    def unavailable_reason(self):
        return "needs REDDIT_CLIENT_ID"


class RecordingUpdater:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def process_turn(self, **kwargs):
        self.calls.append(kwargs)
        return {"entities": 0, "relationships": 0}


def _orchestrator(
    *,
    adapters: Optional[list[SourceAdapter]] = None,
    sm: Any = None,
    cache: Any = None,
    llm: Any = None,
    updater: Any = None,
) -> ResearchOrchestrator:
    registry = SourceRegistry()
    for adapter in (
        adapters
        if adapters is not None
        else [
            FakeAdapter(n, text=RELEVANT) for n in ("wikipedia", "arxiv", "hackernews")
        ]
    ):
        registry.register(adapter)
    synth = FakeSynth(("PostgreSQL ", "keeps versions [1]."))
    return ResearchOrchestrator(
        query_analyzer=FakeAnalyzer(["postgresql mvcc", "postgresql vacuum"]),
        source_registry=registry,
        ingestion_pipeline=FakeIngestion(),
        vector_store=FakeStore(),
        embedder=MagicMock(),
        synthesizer=synth,
        retriever=FakeRetriever(),
        cache=cache,
        db_sessionmaker=sm,
        knowledge_updater=updater,
        agent_llm=llm,
    )


async def _run(orch: ResearchOrchestrator, **kwargs: Any) -> list[dict]:
    kwargs.setdefault("depth", "deep")
    events = [
        {"event": ev["event"], "data": json.loads(ev["data"])}
        async for ev in orch.research(QUERY, **kwargs)
    ]
    await orch.drain_background_tasks()
    return events


def _complete(events: list[dict]) -> dict:
    return next(e for e in events if e["event"] == "complete")["data"]


def _names(events: list[dict]) -> list[str]:
    return [e["event"] for e in events]


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'agent.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    user_id = uuid4()
    async with sm() as session:
        session.add(User(id=user_id, external_id="user"))
        await session.commit()
    yield SimpleNamespace(sm=sm, user_id=user_id)
    await engine.dispose()


class TestDeepRuns:
    async def test_streams_the_agents_work_then_the_answer(self):
        events = await _run(_orchestrator())
        names = _names(events)
        assert events[0] == {
            "event": "status",
            "data": {
                "phase": "planning",
                "session_id": _complete(events)["session_id"],
            },
        }
        assert AGENT_EVENTS <= set(names)
        assert names.index("agent_thinking") < names.index("token")
        assert names[-1] == "complete"
        answer = "".join(e["data"]["content"] for e in events if e["event"] == "token")
        assert answer == "PostgreSQL keeps versions [1]."

    async def test_complete_reports_the_agent_run(self):
        complete = _complete(await _run(_orchestrator()))
        assert complete["agent"]["iterations"] == 2
        assert complete["agent"]["confidence"] > 0.75
        assert complete["agent"]["tools_used"] == ["decompose", "search"]
        assert complete["agent"]["stop_reason"] == "confident enough"
        assert complete["agent"]["insufficient"] is False
        assert complete["sources_used"] == 12  # 3 sources x 2 queries x 2 results
        first = complete["citations"][0]
        assert first["id"] == 1 and first["url"].startswith("https://")
        assert "errors" not in complete

    async def test_unavailable_requested_sources_are_reported(self):
        orch = _orchestrator(
            adapters=[FakeAdapter("wikipedia", text=RELEVANT), _Offline()]
        )
        events = await _run(orch, sources=["wikipedia", "reddit", "nope"])
        errors = {
            e["data"]["source"]: e["data"]["error"]
            for e in events
            if e["event"] == "source_error"
        }
        assert errors == {"reddit": "needs REDDIT_CLIENT_ID", "nope": "unknown source"}
        assert _complete(events)["sources_used"] > 0

    async def test_no_available_sources_ends_cleanly(self):
        events = await _run(_orchestrator(adapters=[_Offline()]), sources=["reddit"])
        assert _names(events) == ["status", "source_error", "complete"]
        assert _complete(events)["errors"] == ["No available sources"]

    async def test_source_failures_reach_the_client(self):
        orch = _orchestrator(
            adapters=[
                FakeAdapter("wikipedia", text=RELEVANT),
                FakeAdapter("arxiv", error="rate limited (HTTP 429)"),
            ]
        )
        events = await _run(orch)
        assert {
            "event": "source_error",
            "data": {"source": "arxiv", "error": "rate limited (HTTP 429)"},
        } in events
        assert _complete(events)["errors"] == ["arxiv: rate limited (HTTP 429)"]

    async def test_follow_ups_run_the_agent_in_context(self):
        orch = _orchestrator()
        sid = str(uuid4())
        events = [
            json.loads(ev["data"])
            async for ev in orch.followup(
                session_id=sid,
                query="And vacuum?",
                augmented_query="Earlier: MVCC.\nNow: And vacuum?",
                depth="deep",
            )
        ]
        assert events[0] == {"phase": "planning", "session_id": sid}
        assert orch._synthesizer.calls[0][0] == "Earlier: MVCC.\nNow: And vacuum?"


class TestOtherDepths:
    @pytest.mark.parametrize("depth", ["quick", "standard"])
    async def test_quick_and_standard_keep_the_fixed_pipeline(self, depth):
        events = await _run(_orchestrator(), depth=depth)
        assert not AGENT_EVENTS & set(_names(events))
        assert "planning" not in [e["data"].get("phase") for e in events]
        assert "agent" not in _complete(events)

    async def test_agent_mode_can_be_switched_off(self, monkeypatch):
        monkeypatch.setenv("AGENT_MODE_ENABLED", "false")
        get_settings.cache_clear()
        events = await _run(_orchestrator())
        assert not AGENT_EVENTS & set(_names(events))


class TestCacheAndPersistence:
    async def test_deep_research_skips_the_cache_but_fills_it(self):
        cache = MagicMock()
        cache.get_research = AsyncMock(return_value=None)
        cache.set_research = AsyncMock()
        cache.set_source_results = AsyncMock()
        await _run(_orchestrator(cache=cache))
        cache.get_research.assert_not_awaited()
        cache.set_research.assert_awaited_once()
        stored = cache.set_research.await_args.args[1]
        assert stored["answer"] == "PostgreSQL keeps versions [1]."

    async def test_the_turn_keeps_the_agents_audit_trail(self, db):
        updater = RecordingUpdater()
        orch = _orchestrator(sm=db.sm, updater=updater)
        events = await _run(orch, user_id=db.user_id)
        sid = UUID(_complete(events)["session_id"])
        async with db.sm() as session:
            turn = (
                await session.execute(
                    select(ResearchTurn).where(ResearchTurn.session_id == sid)
                )
            ).scalar_one()
        metrics = turn.metrics
        assert metrics["depth"] == "deep" and metrics["agent_mode"] is True
        assert metrics["sources"]["wikipedia"]["results"] == 4
        agent = metrics["agent"]
        assert agent["iterations"] == 2 and agent["stop_reason"] == "confident enough"
        assert [s["step"]["action"] for s in agent["steps"]] == ["decompose", "search"]
        assert agent["sub_queries"] == ["postgresql mvcc", "postgresql vacuum"]
        assert turn.answer == "PostgreSQL keeps versions [1]."
        assert len(turn.citations) == len(_complete(events)["citations"])
        assert len(updater.calls) == 1

    async def test_expanding_tags_the_session(self, db):
        llm = ScriptedLLM(
            agent_reason=[
                {"action": "search", "params": {"queries": ["postgresql mvcc"]}},
                {"action": "expand", "params": {"topic": "postgresql vacuum"}},
                {"action": "synthesize"},
            ],
            agent_evaluate={"confidence": 0.6},
        )
        orch = _orchestrator(sm=db.sm, llm=llm)
        events = await _run(orch, user_id=db.user_id)
        async with db.sm() as session:
            saved = await session.get(
                ResearchSession, UUID(_complete(events)["session_id"])
            )
        assert saved.tags == ["agent-expanded"]
        assert _complete(events)["agent"]["tools_used"] == [
            "search",
            "expand",
            "synthesize",
        ]

    async def test_tagging_a_missing_session_is_harmless(self, db):
        orch = _orchestrator(sm=db.sm)
        await orch._tag_session(str(uuid4()), "agent-expanded")


class TestReasoner:
    def test_no_model_without_a_key(self):
        assert _orchestrator()._agent_reasoner() is None

    def test_uses_the_configured_provider_when_it_has_a_key(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key")
        get_settings.cache_clear()
        assert isinstance(_orchestrator()._agent_reasoner(), LLMClient)

    def test_recall_needs_a_signed_in_user_and_a_database(self, db):
        assert _orchestrator(sm=db.sm)._agent_recall(None) is None
        assert _orchestrator()._agent_recall(uuid4()) is None
        assert _orchestrator(sm=db.sm)._agent_recall(uuid4()) is not None


class _Dense:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self._fail = fail

    async def retrieve(self, *, query, session_id, top_k):
        self.calls.append({"query": query, "session_id": session_id, "top_k": top_k})
        if self._fail:
            raise RuntimeError("chroma down")
        from app.db.vector_store import RetrievedChunk
        from tests.test_agents.fakes import chunk

        return [
            RetrievedChunk(
                chunk=chunk("wikipedia", RELEVANT), score=0.9, citation_id="w:1"
            )
        ]


class TestFollowUpRuns:
    CONTEXT = (
        "Previous research context:\nTurn 1\nUser: How does PostgreSQL MVCC work?\n"
        "Assistant: It keeps row versions.\n\nFollow-up question: And vacuum?"
    )

    async def _followup(self, orch: ResearchOrchestrator) -> list[dict]:
        return [
            {"event": ev["event"], "data": json.loads(ev["data"])}
            async for ev in orch.followup(
                session_id=str(uuid4()),
                query="And vacuum?",
                augmented_query=self.CONTEXT,
                depth="deep",
            )
        ]

    async def test_starts_from_the_sessions_own_passages(self):
        orch = _orchestrator()
        dense = _Dense()
        orch._retriever.dense = dense
        events = await self._followup(orch)
        assert dense.calls[0]["query"] == "How does PostgreSQL MVCC work? And vacuum?"
        assert dense.calls[0]["top_k"] == 12
        assert _complete(events)["agent"]["iterations"] >= 1

    async def test_a_failed_lookup_is_harmless(self):
        orch = _orchestrator()
        orch._retriever.dense = _Dense(fail=True)
        events = await self._followup(orch)
        assert _complete(events)["sources_used"] > 0

    def test_follow_up_focus(self):
        from app.core.context_manager import ContextManager

        assert ContextManager.follow_up_focus(self.CONTEXT, "And vacuum?") == (
            "How does PostgreSQL MVCC work? And vacuum?"
        )
        assert ContextManager.follow_up_focus("no turns", " Why? ") == "Why?"
        many = "\n".join(f"User: question {i}" for i in range(5))
        assert (
            ContextManager.follow_up_focus(many, "next") == "question 3 question 4 next"
        )


COMPARISON = "Compare PostgreSQL MVCC vs MySQL InnoDB locking"


async def _run_query(
    orch: ResearchOrchestrator, query: str, **kwargs: Any
) -> list[dict]:
    kwargs.setdefault("depth", "deep")
    events = [
        {"event": ev["event"], "data": json.loads(ev["data"])}
        async for ev in orch.research(query, **kwargs)
    ]
    await orch.drain_background_tasks()
    return events


class TestMultiAgentRuns:
    """Sprint 12 through the orchestrator (CP-4.4.4, CP-4.5.3, CP-4.5.5)."""

    async def test_comparisons_dispatch_the_team(self):
        orch = _orchestrator()
        events = await _run_query(orch, COMPARISON)
        dispatch = next(
            e["data"]
            for e in events
            if e["event"] == "agent_action" and e["data"].get("action") == "dispatch"
        )
        assert dispatch["kind"] == "comparison"
        assert [a["agent"] for a in dispatch["agents"]] == [
            "academic",
            "practitioner",
            "factcheck",
        ]
        speakers = {
            e["data"].get("agent") for e in events if e["event"] in AGENT_EVENTS
        }
        assert {"coordinator", "academic", "practitioner", "factcheck"} <= speakers
        complete = _complete(events)
        assert complete["agent"]["mode"] == "multi"
        assert complete["agent"]["agents"] == ["academic", "practitioner", "factcheck"]
        assert complete["turn_id"] is None  # nothing is saved without a database
        # One answer, written from every perspective.
        assert len(orch._synthesizer.notes) == 1
        assert "Academic agent" in orch._synthesizer.notes[0]
        assert "Practitioner agent" in orch._synthesizer.notes[0]

    async def test_the_trace_is_stored_and_complete_names_the_turn(self, db):
        orch = _orchestrator(sm=db.sm)
        events = await _run_query(orch, COMPARISON, user_id=db.user_id)
        complete = _complete(events)
        sid = UUID(complete["session_id"])
        async with db.sm() as session:
            turn = (
                await session.execute(
                    select(ResearchTurn).where(ResearchTurn.session_id == sid)
                )
            ).scalar_one()
            assert complete["turn_id"] == str(turn.id)
            trace = await load_turn_trace(session, session_id=sid, turn_id=turn.id)
        assert trace is not None and trace.mode == "multi"
        assert trace.route == "comparison"
        assert [t.agent_type for t in trace.traces] == [
            "coordinator",
            "academic",
            "practitioner",
            "factcheck",
        ]
        coordinator = trace.traces[0]
        assert coordinator.iterations[0].action.type == "dispatch"
        assert all(t.total_iterations >= 1 for t in trace.traces)
        assert turn.metrics["agent"]["mode"] == "multi"
        assert turn.metrics["agent"]["route"] == "comparison"
        # Complete comes only after the turn (and its trace) is saved.
        assert _names(events)[-1] == "complete"

    async def test_single_agent_runs_are_traced_too(self, db):
        orch = _orchestrator(sm=db.sm)
        events = await _run(orch, user_id=db.user_id)
        complete = _complete(events)
        assert complete["agent"]["mode"] == "single"
        assert complete["agent"]["agents"] == ["coordinator"]
        async with db.sm() as session:
            trace = await load_turn_trace(
                session,
                session_id=UUID(complete["session_id"]),
                turn_id=UUID(complete["turn_id"]),
            )
        assert trace is not None
        assert [t.agent_type for t in trace.traces] == ["coordinator"]
        assert [i.action.type for i in trace.traces[0].iterations] == [
            "decompose",
            "search",
        ]

    async def test_multi_agent_mode_can_be_switched_off(self, monkeypatch):
        monkeypatch.setenv("AGENT_MULTI_ENABLED", "false")
        get_settings.cache_clear()
        complete = _complete(await _run_query(_orchestrator(), COMPARISON))
        assert complete["agent"]["mode"] == "single"

    async def test_quick_and_standard_have_no_turn_trace(self, db):
        orch = _orchestrator(sm=db.sm)
        events = await _run_query(
            orch, COMPARISON, depth="standard", user_id=db.user_id
        )
        sid = UUID(_complete(events)["session_id"])
        async with db.sm() as session:
            turn = (
                await session.execute(
                    select(ResearchTurn).where(ResearchTurn.session_id == sid)
                )
            ).scalar_one()
            assert (
                await load_turn_trace(session, session_id=sid, turn_id=turn.id) is None
            )
