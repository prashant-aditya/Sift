"""Celery task roots, and one end-to-end traced research request."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from celery import Celery
from celery.exceptions import Retry
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes.research import router as research_router
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.observability import celery_hooks, llm_autotrace, span, trace_store
from app.observability.fastapi_hooks import (
    CorrelationIdMiddleware,
    TraceRootMiddleware,
    drain_pending,
)
from app.sources.base import SourceAdapter, SourceResult
from app.sources.registry import SourceRegistry
from tests.test_observability.conftest import (
    find_spans,
    genai_response,
    running_trace,
    span_names,
)


def _task(name="workers.tasks.search_source", ids=None, retries=0):
    request = SimpleNamespace(sift_ids=ids, retries=retries, headers=None)
    return SimpleNamespace(name=name, request=request)


class TestCeleryHooks:
    def test_publish_stamps_chain_ids(self, dev_env):
        with running_trace(
            "POST /api/v1/research", attributes={"user_id": "u1"}
        ) as trace:
            headers = {"id": "task-123456789"}
            celery_hooks.on_before_publish(
                sender="workers.tasks.search_source", headers=headers
            )
        assert headers["sift_ids"] == {
            "origin_trace_id": trace.trace_id,
            "correlation_id": trace.trace_id,
            "parent_trace_id": trace.trace_id,
            "user_id": "u1",
        }
        assert trace.queued_tasks == [
            {"task_name": "workers.tasks.search_source", "task_id": "task-123456789"}
        ]
        assert trace.root.attributes["queued_tasks"] == [
            "workers.tasks.search_source:task-123"
        ]
        celery_hooks.on_before_publish(sender="x", headers={})  # no trace: no-op

    def test_task_root_is_saved_with_origin(self, dev_env):
        ids = {
            "origin_trace_id": "a" * 32,
            "correlation_id": "a" * 32,
            "parent_trace_id": "b" * 32,
            "user_id": "u1",
        }
        task = _task(ids=ids, retries=1)
        celery_hooks.on_prerun(
            sender=task,
            task_id="t1",
            task=task,
            args=(1,),
            kwargs={"source_name": "wiki"},
        )
        with span("search:wiki"):
            pass
        celery_hooks.on_postrun(task_id="t1", retval={"results": 3}, state="SUCCESS")
        row = trace_store.iter_index_rows()[-1]
        assert row["endpoint"] == "workers.tasks.search_source"
        assert row["content_type"] == "source_search" and row["kind"] == "celery"
        assert row["origin_trace_id"] == "a" * 32 and row["parent_trace_id"] == "b" * 32
        assert row["retries"] == 1 and row["task_state"] == "SUCCESS"
        doc = trace_store.load_trace(row["trace_id"])
        assert doc["root"]["inputs"] == {"args": [1], "kwargs": {"source_name": "wiki"}}
        assert doc["root"]["outputs"] == {"result": {"results": 3}}
        assert span_names(doc["root"]) == ["workers.tasks.search_source", "search:wiki"]

    def test_failure_and_retry(self, dev_env):
        task = _task(name="workers.tasks.refresh_research")
        celery_hooks.on_prerun(task_id="t2", task=task)
        celery_hooks.on_failure(task_id="t2", exception=RuntimeError("boom"))
        celery_hooks.on_postrun(
            task_id="t2", retval=RuntimeError("boom"), state="FAILURE"
        )
        celery_hooks.on_prerun(task_id="t3", task=_task())
        celery_hooks.on_postrun(task_id="t3", retval=Retry("again"), state="RETRY")
        rows = {r["task_id"]: r for r in trace_store.iter_index_rows()}
        assert rows["t2"]["status"] == "error"
        assert rows["t3"]["status"] == "error"
        celery_hooks.on_postrun(task_id="unknown")
        celery_hooks.on_failure(task_id="unknown", exception=RuntimeError())
        celery_hooks.on_prerun(task_id="t4", task=None)

    def test_scope_content_skips_unknown_tasks(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_SCOPE", "content")
        celery_hooks.on_prerun(task_id="t5", task=_task(name="something.else"))
        assert "t5" not in celery_hooks._active

    def test_eager_task_through_real_signals(self, dev_env):
        celery_hooks.install()
        celery_hooks.install()
        # Not the current app and not a shared task: the real chord tests
        # resolve "workers.callbacks.process_results" through current_app.
        app = Celery(
            "tracing-test",
            broker="memory://",
            backend="cache+memory://",
            set_as_current=False,
        )
        app.conf.task_always_eager = True

        @app.task(name="workers.callbacks.process_results", shared=False)
        def double(x):
            with span("inner"):
                return x * 2

        assert double.delay(21).get() == 42
        row = trace_store.iter_index_rows()[-1]
        assert row["content_type"] == "ingestion" and row["task_state"] == "SUCCESS"

    def test_worker_log_format_gets_call_ids(self):
        logger = logging.getLogger("celery-format-test")
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(handler)
        try:
            celery_hooks.add_call_ids_to_format(logger=logger)
            celery_hooks.add_call_ids_to_format(logger=logger)
            assert handler.formatter._fmt == "[%(levelname)s] %(call_ids)s %(message)s"
        finally:
            logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# End to end: the real research route, analyzer and synthesizer, fake Gemini
# ---------------------------------------------------------------------------


class FakeGemini:
    async def generate_content(self, *, model, contents, config=None):
        return genai_response('["What is Python?"]', prompt=120, out=12, cached=20)

    async def generate_content_stream(self, *, model, contents, config=None):
        async def gen():
            yield genai_response("Python is ", usage=False, finish=None)
            yield genai_response("a language [1].", prompt=900, out=30, thoughts=10)

        return gen()


class FakeAdapter(SourceAdapter):
    name = "fake"
    display_name = "Fake"

    async def search(self, query, max_results=None):
        return [
            SourceResult(
                title="Python",
                url="https://example.com/py",
                snippet="s",
                source_name="fake",
            )
        ]

    def is_available(self):
        return True


def _chunk() -> Chunk:
    return Chunk(
        chunk_id="c1",
        text="Python is a programming language.",
        source_url="https://example.com/py",
        source_name="fake",
        source_title="Python",
        chunk_index=0,
        total_chunks=1,
        fetched_at=datetime.now(timezone.utc),
        embedding=[0.1] * 384,
    )


@pytest.fixture
def research_app(dev_env, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "google")
    plan = (
        ("generate_content", llm_autotrace._wrap_async),
        ("generate_content_stream", llm_autotrace._wrap_async_stream),
    )
    for name, wrap in plan:
        llm_autotrace.patch_method(
            FakeGemini, name, lambda orig, w=wrap, n=name: w(orig, n)
        )
    client = SimpleNamespace(aio=SimpleNamespace(models=FakeGemini()))

    analyzer = QueryAnalyzer(api_key="test")
    analyzer._client = client
    synthesizer = Synthesizer(api_key="test")
    synthesizer._client = client
    registry = SourceRegistry()
    registry.register(FakeAdapter())
    pipeline = MagicMock()
    pipeline.process = AsyncMock(return_value=[_chunk()])
    store = MagicMock()
    store.upsert_chunks = MagicMock(return_value=1)
    store.query_session = MagicMock(
        return_value=[RetrievedChunk(chunk=_chunk(), score=0.9, citation_id="fake:c1")]
    )
    embedder = MagicMock()
    embedder.embed = AsyncMock(return_value=[[0.1] * 384])

    app = FastAPI()
    app.include_router(research_router)
    app.add_middleware(TraceRootMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.state.query_analyzer = analyzer
    app.state.synthesizer = synthesizer
    app.state.source_registry = registry
    app.state.ingestion_pipeline = pipeline
    app.state.vector_store = store
    app.state.embedder = embedder
    yield app
    llm_autotrace.uninstall()


async def test_research_request_produces_full_trace(research_app):
    async with AsyncClient(
        transport=ASGITransport(app=research_app), base_url="http://test"
    ) as client:
        resp = await client.post(
            "/api/v1/research", json={"query": "What is Python?", "depth": "quick"}
        )
    await drain_pending()
    assert resp.status_code == 200
    doc = trace_store.load_trace(resp.headers["X-Trace-Id"])
    assert doc is not None
    names = span_names(doc["root"])
    for expected in (
        "db.persist_session",
        "decompose_query",
        "source_fanout",
        "search:fake",
        "vector_store.upsert",
        "hybrid_retrieve",
        "dense_retrieve",
        "synthesize",
        "db.persist_turn",
    ):
        assert expected in names, expected
    calls = find_spans(doc["root"], "llm_call")
    assert [c["attributes"]["role"] for c in calls] == ["decompose", "synthesis"]
    decompose, synthesis = calls
    assert decompose["outputs"]["attempts"][0]["source"] == "sdk"
    assert decompose["attributes"]["cached_input_tokens"] == 20
    assert (
        synthesis["outputs"]["attempts"][0]["raw_output"] == "Python is a language [1]."
    )
    assert synthesis["attributes"]["reasoning_tokens"] == 10
    assert synthesis["inputs"]["messages"][0]["role"] == "system"
    summary = doc["summary"]
    assert summary["llm_calls"] == 2 and summary["estimated_cost_usd"] > 0
    assert summary["depth"] == "quick" and summary["citations"] == 1
    assert doc["session_id"] and doc["query"] == "What is Python?"
    assert doc["root"]["outputs"]["response"]["answer"] == "Python is a language [1]."
    steps = {g["step"] for g in doc["llm_usage"]}
    assert steps == {"decompose_query", "synthesize"}
