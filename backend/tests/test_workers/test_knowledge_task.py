"""The ``extract_knowledge`` Celery task, run eagerly against a temp SQLite DB."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.models import Base, ResearchSession, User
from app.db.session import create_sessionmaker
from app.knowledge import entities as entities_module
from app.knowledge.entities import ExtractionResult, normalize_extraction
from app.knowledge.graph import KnowledgeGraph
from workers.celery_app import celery_app
from workers.tasks import extract_knowledge


class FakeExtractor:
    calls = 0
    error: Exception | None = None

    async def extract(self, *, query: str, answer: str) -> ExtractionResult:
        type(self).calls += 1
        if self.error is not None:
            raise self.error
        return normalize_extraction(
            {
                "entities": [{"name": "Kafka"}, {"name": "RabbitMQ"}],
                "relationships": [
                    {"source": "Kafka", "target": "RabbitMQ", "type": "compared_with"}
                ],
            }
        )


async def _create_db(url: str, user_id: UUID, session_id: UUID) -> None:
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with create_sessionmaker(engine)() as db:
        db.add(User(id=user_id, external_id="worker-user"))
        await db.flush()
        db.add(ResearchSession(id=session_id, user_id=user_id))
        await db.commit()
    await engine.dispose()


async def _session_graph(url: str, user_id: UUID, session_id: UUID):
    engine = create_async_engine(url)
    try:
        return await KnowledgeGraph(create_sessionmaker(engine)).get_session_graph(
            user_id=user_id, session_id=session_id
        )
    finally:
        await engine.dispose()


@pytest.fixture
def env(tmp_path, monkeypatch):
    url = f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(entities_module, "EntityExtractor", FakeExtractor)
    monkeypatch.setattr(FakeExtractor, "calls", 0)
    monkeypatch.setattr(FakeExtractor, "error", None)
    monkeypatch.setattr(celery_app.conf, "task_always_eager", True)
    monkeypatch.setattr(celery_app.conf, "task_eager_propagates", True)
    ids = SimpleNamespace(url=url, user_id=uuid4(), session_id=uuid4())
    asyncio.run(_create_db(url, ids.user_id, ids.session_id))
    return ids


def _kwargs(env) -> dict:
    return {
        "user_id": str(env.user_id),
        "session_id": str(env.session_id),
        "query": "Kafka vs RabbitMQ?",
        "answer": "Kafka is a log; RabbitMQ is a broker.",
    }


def test_task_routes_to_the_ingestion_queue():
    route = celery_app.conf.task_routes["workers.tasks.extract_knowledge"]
    assert route == {"queue": "ingestion"}


def test_extract_knowledge_writes_the_graph(env):
    result = extract_knowledge.apply(kwargs=_kwargs(env)).get()

    assert result == {"entities": 2, "relationships": 1}
    graph = asyncio.run(_session_graph(env.url, env.user_id, env.session_id))
    assert {n.name for n in graph.nodes} == {"kafka", "rabbitmq"}
    assert len(graph.edges) == 1


def test_extract_knowledge_retries_then_fails(env, monkeypatch):
    monkeypatch.setattr(FakeExtractor, "error", RuntimeError("llm down"))
    # Without propagation, eager apply() runs each retry in place.
    monkeypatch.setattr(celery_app.conf, "task_eager_propagates", False)

    result = extract_knowledge.apply(kwargs=_kwargs(env))

    assert result.failed()
    with pytest.raises(RuntimeError, match="llm down"):
        result.get()

    assert FakeExtractor.calls == 3  # first try + max_retries (2)
