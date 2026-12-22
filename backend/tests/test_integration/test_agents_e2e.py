"""CP-4.8.2: a multi-agent run end to end on real infrastructure.

A Deep comparison goes through the HTTP API. The coordinator queues the
specialists on Celery's ``agents`` queue; a real worker (in a thread)
runs them and relays their steps over Redis pub/sub; evidence is chunked,
embedded and stored in a real ChromaDB collection; the trace is saved and
read back through the trace endpoint.

Only the outside world is faked: the language model (scripted), the
embedding model (deterministic vectors) and the search sources.

Needs Redis. Set ``SIFT_INTEGRATION_REDIS_URL`` (or ``REDIS_URL``); the test
uses database 15 of that server and empties it afterwards. Run with
``pytest -m integration``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.api.routes.research import router as research_router
from app.api.routes.sessions import router as sessions_router
from app.config import get_settings
from app.core.orchestrator import ResearchOrchestrator
from app.db.models import Base, ResearchTurn
from app.db.session import create_engine, create_sessionmaker
from app.db.vector_store import VectorStore
from app.ingestion.embedder import DIMENSIONS
from app.ingestion.pipeline import IngestionPipeline
from app.sources.registry import SourceRegistry
from tests.test_agents.fakes import FakeAdapter, FakeAnalyzer, FakeSynth, ScriptedLLM
from tests.test_api.conftest import JWT_SECRET, auth, client_for

pytestmark = pytest.mark.integration

_BASE_REDIS = os.environ.get("SIFT_INTEGRATION_REDIS_URL") or os.environ.get(
    "REDIS_URL", ""
)

COMPARE = "Kafka vs RabbitMQ for event streaming: which is better?"
PAPER = (
    "Benchmarks in the paper show Kafka sustains 2 million messages per second "
    "with partitioned logs, while RabbitMQ peaks far lower in the same setup."
)
FORUM = (
    "In production we found RabbitMQ easier to operate for small queues, but "
    "Kafka handled our event streaming load of 500k messages per second."
)
OWNER = auth("e2e-owner", email="owner@example.test")


def _redis_url() -> str:
    """Database 15 of the configured server, or skip when there is none."""
    if not _BASE_REDIS:
        pytest.skip("set SIFT_INTEGRATION_REDIS_URL or REDIS_URL")
    import redis

    base = _BASE_REDIS.rsplit("/", 1)[0] if _BASE_REDIS.count("/") > 2 else _BASE_REDIS
    url = f"{base}/15"
    try:
        redis.Redis.from_url(url, socket_connect_timeout=2).ping()
    except Exception as exc:  # pragma: no cover - depends on the machine
        pytest.skip(f"Redis not reachable at {url}: {exc}")
    return url


class HashEmbedder:
    """Deterministic vectors from word hashes: similar texts land close."""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec = [0.0] * DIMENSIONS
            for word in text.lower().split():
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                vec[h % DIMENSIONS] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            vectors.append([v / norm for v in vec])
        return vectors


def _judge(prompt: str) -> dict[str, Any]:
    academic = "(arxiv" in prompt or "(wikipedia" in prompt
    return {
        "confidence": 0.85 if academic else 0.8,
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


def _events(body: str) -> list[dict[str, Any]]:
    events, name = [], None
    for line in body.splitlines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and name:
            events.append({"event": name, "data": json.loads(line[5:].strip())})
            name = None
    return events


@pytest.fixture
def redis_url(monkeypatch) -> Any:
    url = _redis_url()
    # Settings.redis_url (the agent relay) reads UPSTASH_REDIS_URL.
    monkeypatch.setenv("UPSTASH_REDIS_URL", url)
    monkeypatch.setenv("REDIS_URL", url)
    get_settings.cache_clear()
    yield url
    import redis

    redis.Redis.from_url(url).flushdb()


async def test_multi_agent_run_on_celery_redis_and_chroma(
    tmp_path, monkeypatch, redis_url, caplog
):
    from celery.contrib.testing.worker import start_worker

    import app.core.factory as factory
    import workers.agents as agent_tasks
    from workers.celery_app import celery_app

    db_url = f"sqlite+aiosqlite:///{tmp_path / 'e2e.db'}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SUPABASE_JWT_SECRET", JWT_SECRET)
    monkeypatch.setenv("KNOWLEDGE_EXTRACTION_ENABLED", "false")
    get_settings.cache_clear()

    # Real storage and ingestion; fake model, embeddings and sources.
    registry = SourceRegistry()
    for name, text in (
        ("arxiv", PAPER),
        ("wikipedia", PAPER),
        ("hackernews", FORUM),
        ("duckduckgo", FORUM),
    ):
        registry.register(FakeAdapter(name, text=text))
    embedder = HashEmbedder()
    vector_store = VectorStore(persist_dir=str(tmp_path / "chroma"))
    ingestion = IngestionPipeline(embedder=embedder)  # type: ignore[arg-type]
    synth = FakeSynth(("Kafka ", "is faster [1]; RabbitMQ is simpler [2]."))
    llm = ScriptedLLM(
        agent_route={"kind": "comparison", "reason": "It compares two brokers."},
        agent_evaluate=_judge,
        agent_verify={"verdict": "supported", "note": "Benchmarks agree."},
    )
    monkeypatch.setattr(ResearchOrchestrator, "_agent_reasoner", lambda self: llm)

    # The worker builds its pipeline with the factory: same parts.
    worker_builds: list[str] = []

    def build_orchestrator(*, db_sessionmaker: Any, embedder: Any = None):
        worker_builds.append(threading.current_thread().name)
        return ResearchOrchestrator(
            query_analyzer=FakeAnalyzer(["kafka throughput", "rabbitmq operations"]),
            source_registry=registry,
            ingestion_pipeline=ingestion,
            vector_store=vector_store,
            embedder=embedder,
            synthesizer=synth,
            db_sessionmaker=db_sessionmaker,
        )

    monkeypatch.setattr(factory, "build_orchestrator", build_orchestrator)
    monkeypatch.setattr(agent_tasks, "_embedder", embedder)

    # Celery reads these variables ahead of its own config.
    monkeypatch.setenv("CELERY_BROKER_URL", redis_url)
    monkeypatch.setenv("CELERY_RESULT_BACKEND", redis_url)
    for key in ("broker_url", "result_backend"):
        monkeypatch.setitem(celery_app.conf, key, redis_url)
    # Connection pools are cached per app: start fresh ones on the test broker.
    monkeypatch.setattr(celery_app, "_pool", None)
    monkeypatch.setattr(celery_app.amqp, "_producer_pool", None)

    engine = create_engine(get_settings())
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = create_sessionmaker(engine)

    app = FastAPI()
    app.include_router(research_router)
    app.include_router(sessions_router)
    app.state.db_engine = engine
    app.state.db_sessionmaker = sessionmaker
    app.state.query_analyzer = FakeAnalyzer(["kafka throughput", "rabbitmq ops"])
    app.state.source_registry = registry
    app.state.ingestion_pipeline = ingestion
    app.state.vector_store = vector_store
    app.state.embedder = embedder
    app.state.synthesizer = synth
    app.state.celery_app = celery_app

    caplog.set_level(logging.WARNING, logger="app.agents.coordinator")
    try:
        with start_worker(
            celery_app,
            pool="solo",
            concurrency=1,
            queues=["agents"],
            perform_ping_check=False,
            shutdown_timeout=20,
        ):
            async with client_for(app) as c:
                res = await c.post(
                    "/api/v1/research",
                    json={"query": COMPARE, "depth": "deep"},
                    headers=OWNER,
                    timeout=120,
                )
                assert res.status_code == 200
                events = _events(res.text)
                complete = next(e["data"] for e in events if e["event"] == "complete")
                sid, turn_id = complete["session_id"], complete["turn_id"]
                assert turn_id

                trace = await c.get(
                    f"/api/v1/sessions/{sid}/turns/{turn_id}/trace", headers=OWNER
                )
    finally:
        await engine.dispose()

    # The specialists ran in the Celery worker, not in this process.
    assert len(worker_builds) == 2
    assert all(name != threading.current_thread().name for name in worker_builds)
    assert "running it in-process" not in caplog.text

    # Their steps reached the stream through Redis.
    thinking_agents = {
        e["data"].get("agent") for e in events if e["event"] == "agent_thinking"
    }
    assert thinking_agents == {"coordinator", "academic", "practitioner", "factcheck"}
    assert not [e for e in events if e["event"] == "error"]
    answer = "".join(e["data"]["content"] for e in events if e["event"] == "token")
    assert "Kafka is faster [1]" in answer

    # Evidence went through ingestion into the session's Chroma collection.
    stored = vector_store.query_session(
        session_id=sid,
        query_embedding=(await embedder.embed(["kafka"]))[0],
        n_results=5,
    )
    assert stored and {r.chunk.source_name for r in stored} & {"arxiv", "wikipedia"}

    # The turn records the team run.
    async with sessionmaker() as db:
        turn = await db.get(ResearchTurn, uuid.UUID(turn_id))
        assert turn is not None
        agent_metrics = (turn.metrics or {}).get("agent") or {}
        assert agent_metrics.get("mode") == "multi"
        assert agent_metrics.get("dispatcher") == "celery"
        assert not agent_metrics.get("fell_back")
        turns = (
            await db.execute(
                select(ResearchTurn).where(ResearchTurn.session_id == uuid.UUID(sid))
            )
        ).scalars()
        assert len(list(turns)) == 1

    # The trace is stored and readable through the API.
    assert trace.status_code == 200
    body = trace.json()
    assert [t["agent_type"] for t in body["traces"]] == [
        "coordinator",
        "academic",
        "practitioner",
        "factcheck",
    ]
    assert [d["agent"] for d in body["agents_dispatched"]] == [
        "academic",
        "practitioner",
        "factcheck",
    ]
    for agent_trace in body["traces"]:
        assert agent_trace["total_iterations"] == len(agent_trace["iterations"]) >= 1
        for it in agent_trace["iterations"]:
            assert it["reasoning"] and it["action"]["type"]
