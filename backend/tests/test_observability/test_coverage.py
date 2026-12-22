"""Nothing Sift does goes untraced.

The first two tests read the real app and the real Celery registry, so adding a
route or a task without registering it in ``content_apis`` fails here. The rest
cover what is recorded without any code in the caller: SQL queries, outgoing
HTTP calls, Redis commands and in-process background work.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import synthesizer as synthesizer_module
from app.core.synthesizer import Synthesizer
from app.observability import (
    content_apis,
    io_autotrace,
    llm_call,
    span,
    trace_sink,
    trace_store,
    tracing,
)
from app.observability.fastapi_hooks import (
    CorrelationIdMiddleware,
    TraceRootMiddleware,
    drain_pending,
)
from tests.test_observability.conftest import find_spans, running_trace


@pytest.fixture
def io_hooks():
    io_autotrace.uninstall()
    io_autotrace.install()
    yield
    io_autotrace.uninstall()  # conftest undoes the httpx and redis patches


def _app_routes() -> set[tuple[str, str]]:
    from app.main import app

    return {
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute) and not content_apis.is_untraced_path(route.path)
        for method in route.methods - {"HEAD", "OPTIONS"}
    }


class TestEverythingIsRegistered:
    def test_every_route_has_a_type_and_a_save_rule(self):
        routes = _app_routes()
        assert len(routes) >= 30
        assert routes - set(content_apis.CONTENT_ROUTES) == set(), (
            "Add these routes to app/observability/content_apis.py"
        )
        assert set(content_apis.CONTENT_ROUTES) - routes == set(), (
            "These registered routes no longer exist"
        )

    def test_every_celery_task_has_a_type_and_a_save_rule(self):
        import workers.agents  # noqa: F401
        import workers.callbacks  # noqa: F401
        import workers.scheduled  # noqa: F401
        import workers.tasks  # noqa: F401
        from workers.celery_app import celery_app

        tasks = {name for name in celery_app.tasks if name.startswith("workers.")}
        assert tasks == set(content_apis.CONTENT_TASKS)

    def test_no_run_is_silently_dropped(self):
        rules = [
            *content_apis.CONTENT_ROUTES.values(),
            *content_apis.CONTENT_TASKS.values(),
        ]
        saved = {tracing.PERSIST_ALWAYS, tracing.PERSIST_LIGHT}
        assert {rule for _type, rule in rules} == saved


class TestQuickReads:
    def _run(self, *, error: bool = False, content_type: str = "notifications") -> str:
        trace, _ = tracing.begin_trace(
            "GET /x", content_type=content_type, persist=tracing.PERSIST_LIGHT
        )
        tracing.end_trace(trace, error=RuntimeError("boom") if error else None)
        folder = tracing.flush(trace)
        assert folder is not None
        return folder

    def test_saved_apart_from_the_main_runs(self, dev_env):
        assert "_light-notifications_" in self._run()
        row = trace_store.iter_index_rows()[-1]
        assert row["light"] is True and trace_store.load_trace(row["trace_id"])
        assert trace_store.list_rows(exclude_light=True) == []
        assert len(trace_store.list_rows()) == 1
        assert trace_store.search("notifications")["count"] == 1
        assert trace_store.search("notifications", exclude_light=True)["count"] == 0

    def test_a_failed_read_counts_as_a_full_run(self, dev_env):
        assert "light-" not in self._run(error=True)
        assert len(trace_store.list_rows(exclude_light=True)) == 1

    def test_they_never_push_out_research(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_KEEP_RUNS", "2")
        monkeypatch.setenv("TRACE_KEEP_LIGHT_RUNS", "3")
        with running_trace(
            content_type="research", persist=tracing.PERSIST_ALWAYS
        ) as research:
            pass
        kept = tracing.flush(research)
        for _ in range(8):
            self._run()
        self._run(content_type="sessions")
        base = trace_sink.trace_config.trace_dir()
        names = [p.name for p in base.iterdir()]
        assert kept in names
        assert sum("light-notifications" in n for n in names) == 3
        assert sum("light-sessions" in n for n in names) == 1

    async def test_scope_content_leaves_them_out(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_SCOPE", "content")
        app = FastAPI()
        app.add_middleware(TraceRootMiddleware)
        app.add_middleware(CorrelationIdMiddleware)

        @app.get("/api/v1/notifications")
        async def read() -> list[str]:
            return []

        @app.patch("/api/v1/sessions/{session_id}")
        async def rename(session_id: str) -> dict[str, str]:
            return {"id": session_id}

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            await c.get("/api/v1/notifications")
            await c.patch("/api/v1/sessions/abc")
        await drain_pending()
        (row,) = trace_store.iter_index_rows()
        assert row["content_type"] == "sessions"
        # The session a request is about is a fact of the run, from its path.
        assert row["session_id"] == "abc"


class TestIo:
    async def test_queries_are_added_up_on_their_step(self, dev_env, io_hooks):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        with running_trace() as trace:
            async with engine.connect() as conn:
                with span("load"):
                    for n in range(25):
                        await conn.execute(text("SELECT :secret"), {"secret": n})
                await conn.execute(text("SELECT 'root'"))
        await engine.dispose()
        (step,) = find_spans(trace.to_dict()["root"], "load")
        assert step["attributes"]["db_queries"] == 25
        assert step["attributes"]["db_ms"] >= 0
        listed = step["attributes"]["db_statements"]
        assert len(listed) == tracing.MAX_STATEMENTS_PER_SPAN
        assert listed[0]["sql"] == "SELECT ?"  # the text, never the values
        assert trace.root.attributes["db_queries"] == 1
        assert trace.summary()["db_queries"] == 26

    async def test_summary_capture_keeps_counts_only(
        self, dev_env, io_hooks, monkeypatch
    ):
        monkeypatch.setenv("TRACE_CAPTURE_LEVEL", "summary")
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        with running_trace() as trace:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        await engine.dispose()
        assert trace.root.attributes["db_queries"] == 1
        assert "db_statements" not in trace.root.attributes

    async def test_http_calls_get_a_step(self, dev_env, io_hooks):
        def handler(request: httpx.Request) -> httpx.Response:
            code = 429 if request.url.path == "/busy" else 200
            return httpx.Response(code, json={"ok": True})

        transport = httpx.MockTransport(handler)
        with running_trace() as trace:
            async with httpx.AsyncClient(transport=transport) as client:
                await client.get(
                    "https://api.example.com/search?q=raft&key=k1&api_key=k2",
                    headers={"Authorization": "Bearer k3"},
                )
            with httpx.Client(transport=transport) as sync_client:
                sync_client.get("https://api.example.com/busy")
        doc = trace.to_dict()
        ok, busy = find_spans(doc["root"], "http api.example.com")
        assert ok["attributes"]["path"] == "/search"
        assert ok["attributes"]["status"] == 200 and ok["status"] == "ok"
        assert ok["inputs"]["query"]["q"] == "raft"
        assert busy["status"] == "error" and "429" in busy["error"]["message"]
        assert doc["summary"]["http_calls"] == 2
        assert doc["status"] == "ok"  # a failed call doesn't fail the run
        for secret in ("k1", "k2", "k3"):
            assert secret not in str(doc["root"])

    async def test_a_failed_http_call_is_recorded_and_raised(self, dev_env, io_hooks):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route", request=request)

        with running_trace() as trace:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)
            ) as client:
                with pytest.raises(httpx.ConnectError):
                    await client.get("https://down.example.com/")
        (step,) = find_spans(trace.to_dict()["root"], "http down.example.com")
        assert step["error"]["type"] == "ConnectError"
        assert trace.summary()["http_calls"] == 1

    async def test_a_streamed_nvidia_answer_reports_its_tokens(
        self, dev_env, monkeypatch
    ):
        """NVIDIA only counts a streamed answer's tokens when asked to."""

        def handler(request: httpx.Request) -> httpx.Response:
            asked = json.loads(request.content).get("stream_options") or {}
            events = [{"choices": [{"delta": {"content": "Hello [1]."}}]}]
            if asked.get("include_usage"):
                usage = {"prompt_tokens": 900, "completion_tokens": 40}
                events.append({"choices": [], "usage": usage})
            body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
            return httpx.Response(200, content=f"{body}data: [DONE]\n\n".encode())

        real_client = httpx.AsyncClient
        monkeypatch.setattr(
            synthesizer_module.httpx,
            "AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
        )
        synthesizer = Synthesizer(api_key="g-key", model="gemini-x")
        with running_trace() as trace:
            tokens = [
                token
                async for token in synthesizer._synthesize_via_nvidia(
                    "question",
                    temperature=0.3,
                    max_tokens=100,
                    model="nvidia/some-model",
                    api_key="n-key",
                )
            ]
        assert tokens == ["Hello [1]."]
        summary = trace.summary()
        assert (summary["input_tokens"], summary["output_tokens"]) == (900, 40)

    async def test_llm_requests_are_not_listed_twice(self, dev_env, io_hooks):
        transport = httpx.MockTransport(lambda _r: httpx.Response(200, json={}))
        with running_trace() as trace:
            with llm_call(provider="nvidia", model="m", role="r"):
                async with httpx.AsyncClient(transport=transport) as client:
                    await client.post("https://llm.example.com/v1/chat")
        assert find_spans(trace.to_dict()["root"], "http llm.example.com") == []
        assert "http_calls" not in trace.summary()

    async def test_redis_commands_are_added_up(self, dev_env, io_hooks, monkeypatch):
        from redis.asyncio import Redis

        client = Redis()
        # Reaches the patched command, not a server.
        monkeypatch.setattr(
            client, "initialize", AsyncMock(side_effect=ConnectionError("no redis"))
        )
        monkeypatch.setattr(
            client.connection_pool,
            "get_connection",
            AsyncMock(side_effect=ConnectionError("no redis")),
        )
        with running_trace() as trace:
            with span("cache_lookup"):
                with pytest.raises(ConnectionError):
                    await client.get("k")
        (step,) = find_spans(trace.to_dict()["root"], "cache_lookup")
        assert step["attributes"]["redis_calls"] == 1

    async def test_nothing_is_recorded_without_a_trace(self, io_hooks):
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT 7"))).scalar() == 7
        await engine.dispose()

    def test_install_twice_hooks_once(self, io_hooks):
        assert io_autotrace.install() == []


class TestBackgroundCoroutines:
    async def test_gets_its_own_run_linked_to_the_request(self, dev_env):
        async def update(**kwargs: str) -> None:
            with span("knowledge.extract"):
                await asyncio.sleep(0)

        with running_trace("POST /r", attributes={"user_id": "u1"}) as request:
            run = tracing.bind_background(
                update,
                name="knowledge_update",
                content_type="knowledge_update",
                persist=tracing.PERSIST_ALWAYS,
            )
            task = asyncio.get_running_loop().create_task(
                run(session_id="s1"), context=contextvars.Context()
            )
        await task
        row = trace_store.iter_index_rows()[-1]
        assert row["endpoint"] == "knowledge_update" and row["kind"] == "background"
        assert row["origin_trace_id"] == request.trace_id and row["user_id"] == "u1"
        doc = trace_store.load_trace(row["trace_id"])
        assert doc["root"]["inputs"] == {"session_id": "s1"}
        assert find_spans(doc["root"], "knowledge.extract")
        assert find_spans(request.to_dict()["root"], "knowledge.extract") == []

    async def test_a_failure_is_saved_and_raised(self, dev_env):
        async def update() -> None:
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError):
            await tracing.bind_background(update, name="job")()
        row = trace_store.iter_index_rows()[-1]
        assert row["endpoint"] == "job" and row["status"] == "error"

    async def test_the_inline_knowledge_update_uses_it(self, dev_env, monkeypatch):
        from app.core import orchestrator as module

        updater = SimpleNamespace(process_turn=AsyncMock())
        orch = module.ResearchOrchestrator.__new__(module.ResearchOrchestrator)
        orch._celery_app = None
        orch._knowledge_updater = updater
        orch._background_tasks = set()
        monkeypatch.setattr(
            module,
            "get_settings",
            lambda: SimpleNamespace(knowledge_extraction_enabled=True),
        )
        with running_trace() as request:
            orch._schedule_knowledge_update(
                user_id="u1", session_id="s1", turn_id="t1", query="q", answer="a"
            )
        await orch.drain_background_tasks()
        updater.process_turn.assert_awaited_once()
        row = trace_store.iter_index_rows()[-1]
        assert row["content_type"] == "knowledge_update"
        assert row["origin_trace_id"] == request.trace_id
