"""CP-3.1.4 / CP-3.2.4: knowledge-graph updates scheduled after synthesis."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.cache.redis_cache import CacheResult
from app.core.orchestrator import ResearchOrchestrator
from app.core.prompts import NO_SOURCES_RESPONSE
from app.db.models import (
    Base,
    ResearchSession,
    ResearchTurn,
    User,
    session_title_from_query,
)
from app.db.session import create_sessionmaker
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.sources.base import SourceAdapter, SourceResult
from app.sources.registry import SourceRegistry


class _Adapter(SourceAdapter):
    name = "fake"
    display_name = "Fake"

    async def search(self, query, max_results=None):
        return [
            SourceResult(
                title="Kafka vs RabbitMQ",
                url="https://example.com/a",
                snippet="s",
                source_name=self.name,
            )
        ]

    def is_available(self):
        return True


def _chunk() -> Chunk:
    return Chunk(
        chunk_id="c1",
        text="Kafka is a log; RabbitMQ is a broker.",
        source_url="https://example.com/a",
        source_name="fake",
        source_title="Kafka vs RabbitMQ",
        chunk_index=0,
        total_chunks=1,
        fetched_at=datetime.now(timezone.utc),
        embedding=[0.1] * 384,
    )


class RecordingUpdater:
    def __init__(self, error: Exception | None = None):
        self.calls: list[dict] = []
        self.error = error

    async def process_turn(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return {"entities": 0, "relationships": 0}


def _orchestrator(
    *,
    sm=None,
    updater=None,
    celery_app=None,
    cache=None,
    tokens=("Kafka ", "beats ", "RabbitMQ [1]."),
    with_sources=True,
) -> ResearchOrchestrator:
    analyzer = MagicMock()
    analyzer.decompose = AsyncMock(return_value=["kafka vs rabbitmq"])
    registry = SourceRegistry()
    if with_sources:
        registry.register(_Adapter())
    pipeline = MagicMock()
    pipeline.process = AsyncMock(return_value=[_chunk()])
    store = MagicMock()
    store.upsert_chunks = MagicMock(return_value=1)
    store.query_session = MagicMock(
        return_value=[RetrievedChunk(chunk=_chunk(), score=0.9, citation_id="fake:c1")]
    )
    embedder = MagicMock()
    embedder.embed = AsyncMock(return_value=[[0.1] * 384])
    synth = MagicMock()

    async def _synthesize(query, chunks, **kwargs):
        for token in tokens:
            yield token

    synth.synthesize = _synthesize
    return ResearchOrchestrator(
        query_analyzer=analyzer,
        source_registry=registry,
        ingestion_pipeline=pipeline,
        vector_store=store,
        embedder=embedder,
        synthesizer=synth,
        celery_app=celery_app,
        cache=cache,
        db_sessionmaker=sm,
        knowledge_updater=updater,
    )


async def _run(orch: ResearchOrchestrator, **kwargs) -> list[dict]:
    events = [
        {"event": ev["event"], "data": json.loads(ev["data"])}
        async for ev in orch.research("Kafka vs RabbitMQ?", **kwargs)
    ]
    await orch.drain_background_tasks()
    return events


def _session_id(events: list[dict]) -> str:
    return next(e for e in events if e["event"] == "complete")["data"]["session_id"]


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'o.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    user_id = uuid4()
    async with sm() as session:
        session.add(User(id=user_id, external_id="user"))
        await session.commit()
    yield SimpleNamespace(sm=sm, user_id=user_id)
    await engine.dispose()


def _cache(answer: str, *, fresh: bool):
    cache = MagicMock()
    cache.get_research = AsyncMock(
        return_value=CacheResult(
            data={"answer": answer, "citations": [], "sources_used": 2},
            ttl_seconds=1000 if fresh else 10,
            is_fresh=fresh,
        )
    )
    return cache


class TestSessionTitle:
    def test_title_comes_from_the_question(self):
        assert (
            session_title_from_query("  Kafka\n vs   RabbitMQ? ")
            == "Kafka vs RabbitMQ?"
        )
        assert session_title_from_query("") == "Untitled session"

    def test_long_questions_are_cut_at_a_word(self):
        query = "How does PostgreSQL MVCC handle concurrent updates " * 4
        title = session_title_from_query(query)
        assert len(title) <= 80
        assert title.endswith("\u2026")
        assert query.startswith(title[:-1])
        assert not title[:-1].endswith(" ")

    async def test_first_question_names_the_session(self, db):
        orch = _orchestrator(sm=db.sm)
        events = await _run(orch, user_id=db.user_id)
        async with db.sm() as session:
            saved = await session.get(ResearchSession, UUID(_session_id(events)))
        assert saved.name == "Kafka vs RabbitMQ?"

    async def test_follow_ups_keep_the_title_and_update_activity(self, db):
        orch = _orchestrator(sm=db.sm)
        sid = str(uuid4())
        await orch._persist_session(sid, user_id=db.user_id)
        for query in ("first question", "second question"):
            await orch._persist_turn(
                session_id=sid,
                user_id=db.user_id,
                query=query,
                answer="a",
                citations=[],
                metrics={},
            )
            async with db.sm() as session:
                saved = await session.get(ResearchSession, UUID(sid))
            stamp = saved.updated_at
        assert saved.name == "first question"
        assert stamp is not None

    async def test_a_renamed_session_keeps_its_name(self, db):
        orch = _orchestrator(sm=db.sm)
        sid = uuid4()
        async with db.sm() as session:
            session.add(ResearchSession(id=sid, user_id=db.user_id, name="My notes"))
            await session.commit()
        await orch._persist_turn(
            session_id=str(sid), query="q", answer="a", citations=[], metrics={}
        )
        async with db.sm() as session:
            assert (await session.get(ResearchSession, sid)).name == "My notes"


class TestPersistTurn:
    async def test_returns_the_saved_turn_id(self, db):
        orch = _orchestrator(sm=db.sm)
        turn_id = await orch._persist_turn(
            session_id=str(uuid4()),
            user_id=db.user_id,
            query="q",
            answer="a",
            citations=[],
            metrics={},
        )
        assert turn_id is not None
        async with db.sm() as session:
            assert await session.get(ResearchTurn, UUID(turn_id)) is not None

    async def test_returns_none_without_a_database(self):
        orch = _orchestrator()
        assert (
            await orch._persist_turn(
                session_id=str(uuid4()),
                query="q",
                answer="a",
                citations=[],
                metrics={},
            )
            is None
        )


class TestKnowledgeUpdateScheduling:
    async def test_signed_in_research_updates_the_graph(self, db):
        updater = RecordingUpdater()
        orch = _orchestrator(sm=db.sm, updater=updater)

        events = await _run(orch, user_id=db.user_id)

        assert updater.calls == [
            {
                "user_id": str(db.user_id),
                "session_id": _session_id(events),
                "query": "Kafka vs RabbitMQ?",
                "answer": "Kafka beats RabbitMQ [1].",
            }
        ]

    async def test_anonymous_research_is_skipped(self):
        updater = RecordingUpdater()
        await _run(_orchestrator(updater=updater))
        assert updater.calls == []

    async def test_no_sources_is_skipped(self, db):
        updater = RecordingUpdater()
        orch = _orchestrator(sm=db.sm, updater=updater, with_sources=False)
        await _run(orch, user_id=db.user_id)
        assert updater.calls == []

    async def test_no_information_answer_is_skipped(self, db):
        updater = RecordingUpdater()
        orch = _orchestrator(sm=db.sm, updater=updater, tokens=(NO_SOURCES_RESPONSE,))
        await _run(orch, user_id=db.user_id)
        assert updater.calls == []

    @pytest.mark.parametrize("fresh", [True, False])
    async def test_cache_hits_update_the_graph(self, db, fresh):
        updater = RecordingUpdater()
        orch = _orchestrator(
            sm=db.sm, updater=updater, cache=_cache("Cached Kafka answer.", fresh=fresh)
        )

        await _run(orch, user_id=db.user_id)

        assert [c["answer"] for c in updater.calls] == ["Cached Kafka answer."]

    async def test_disabled_by_setting(self, db, monkeypatch):
        monkeypatch.setenv("KNOWLEDGE_EXTRACTION_ENABLED", "false")
        updater = RecordingUpdater()
        await _run(_orchestrator(sm=db.sm, updater=updater), user_id=db.user_id)
        assert updater.calls == []

    async def test_update_failure_does_not_break_research(self, db):
        updater = RecordingUpdater(error=RuntimeError("llm down"))
        events = await _run(
            _orchestrator(sm=db.sm, updater=updater), user_id=db.user_id
        )
        assert events[-1]["event"] == "complete"
        assert len(updater.calls) == 1


class TestCeleryDispatch:
    _ARGS = dict(
        turn_id="turn-1", session_id="sess-1", query="q", answer="  An answer.  "
    )

    async def test_enqueues_extract_knowledge_on_the_ingestion_queue(self):
        celery_app = MagicMock()
        updater = RecordingUpdater()
        orch = _orchestrator(celery_app=celery_app, updater=updater)
        user_id = uuid4()

        orch._schedule_knowledge_update(user_id=user_id, **self._ARGS)

        celery_app.signature.assert_called_once_with(
            "workers.tasks.extract_knowledge",
            kwargs={
                "user_id": str(user_id),
                "session_id": "sess-1",
                "query": "q",
                "answer": "An answer.",
            },
            queue="ingestion",
        )
        celery_app.signature.return_value.apply_async.assert_called_once_with()
        await orch.drain_background_tasks()
        assert updater.calls == []

    async def test_enqueue_failure_falls_back_to_in_process(self):
        celery_app = MagicMock()
        celery_app.signature.return_value.apply_async.side_effect = ConnectionError
        updater = RecordingUpdater()
        orch = _orchestrator(celery_app=celery_app, updater=updater)

        orch._schedule_knowledge_update(user_id=uuid4(), **self._ARGS)
        await orch.drain_background_tasks()

        assert [c["answer"] for c in updater.calls] == ["An answer."]

    async def test_enqueue_failure_without_updater_is_quiet(self):
        celery_app = MagicMock()
        celery_app.signature.return_value.apply_async.side_effect = ConnectionError
        orch = _orchestrator(celery_app=celery_app)

        orch._schedule_knowledge_update(user_id=uuid4(), **self._ARGS)

        assert not orch._background_tasks

    async def test_unsaved_turn_is_skipped(self):
        celery_app = MagicMock()
        orch = _orchestrator(celery_app=celery_app)

        orch._schedule_knowledge_update(
            user_id=uuid4(), **{**self._ARGS, "turn_id": None}
        )

        celery_app.signature.assert_not_called()
