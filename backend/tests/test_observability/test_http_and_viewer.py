"""Request roots (JSON + SSE), response headers, and the viewer API."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sse_starlette.sse import EventSourceResponse

from app.api.routes.traces import router as traces_router
from app.observability import annotate, llm_call, span, trace_config, trace_store
from app.observability.fastapi_hooks import (
    CorrelationIdMiddleware,
    TraceRootMiddleware,
    drain_pending,
)
from tests.test_observability.conftest import VIEWER_KEY, find_spans

AUTH = {"Authorization": f"Bearer {VIEWER_KEY}"}


def build_app() -> FastAPI:
    app = FastAPI()

    @app.post("/api/v1/research")
    async def research(body: dict):
        async def events():
            yield {"event": "status", "data": json.dumps({"phase": "synthesizing"})}
            with llm_call(
                provider="google", model="gemini-2.5-flash", role="synthesis"
            ) as call:
                for tok in ["Hello ", "world"]:
                    yield {"event": "token", "data": json.dumps({"content": tok})}
                call.record_usage(1200, 40)
            yield {"event": "complete", "data": json.dumps({"citations": []})}

        return EventSourceResponse(events())

    @app.post("/api/v1/items/{item_id}")
    async def item(item_id: str, body: dict):
        with span("lookup", inputs={"item_id": item_id}):
            annotate(found=True)
            with llm_call(
                provider="google", model="gemini-2.5-flash", role="label"
            ) as call:
                call.record_usage(500, 10)
        return {"item": item_id, "label": "ok", "echo": body}

    @app.get("/api/v1/quiet")
    async def quiet():
        return {"ok": True}

    @app.get("/api/v1/broken")
    async def broken():
        raise HTTPException(status_code=503, detail="down")

    @app.get("/api/v1/crash")
    async def crash():
        raise RuntimeError("kaboom")

    @app.get("/api/v1/health")
    async def health():
        return {"status": "ok"}

    app.include_router(traces_router)
    app.add_middleware(TraceRootMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    return app


@pytest.fixture
async def client():
    app = build_app()
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://test",
    ) as c:
        yield c


def _rows():
    return trace_store.iter_index_rows()


class TestRequestRoots:
    async def test_share_tokens_are_not_recorded(self, dev_env, client):
        resp = await client.post(
            "/api/v1/items/42?share=s3cret-link&verbose=1",
            json={"q": "see http://sift.test/session/1?share=s3cret-link#top"},
        )
        await drain_pending()
        doc = trace_store.load_trace(resp.headers["X-Trace-Id"])
        assert "s3cret-link" not in json.dumps(doc)
        inputs = doc["root"]["inputs"]
        assert inputs["query"] == {"share": "***redacted***", "verbose": "1"}
        assert inputs["body"] == {
            "q": "see http://sift.test/session/1?share=***redacted***#top"
        }

    async def test_ids_on_every_response_even_with_tracing_off(self, client):
        resp = await client.get(
            "/api/v1/quiet", headers={"X-Correlation-ID": "caller-123"}
        )
        assert len(resp.headers["X-Trace-Id"]) == 32
        assert resp.headers["X-Correlation-ID"] == "caller-123"
        assert "X-LLM-Usage" not in resp.headers
        bad = await client.get("/api/v1/quiet", headers={"X-Correlation-ID": "bad id!"})
        assert "X-Correlation-ID" not in bad.headers

    async def test_json_route_root_and_usage_header(self, dev_env, client):
        resp = await client.post(
            "/api/v1/items/42?verbose=1",
            json={"q": "hello", "password": "hunter2"},
            headers={"X-Correlation-ID": "caller-1"},
        )
        await drain_pending()
        assert resp.status_code == 200
        usage = json.loads(resp.headers["X-LLM-Usage"])
        assert usage[0]["step"] == "lookup" and usage[0]["calls"] == 1
        trace_id = resp.headers["X-Trace-Id"]
        row = _rows()[-1]
        assert row["trace_id"] == trace_id
        assert row["endpoint"] == "POST /api/v1/items/{item_id}"
        assert row["path"] == "/api/v1/items/42"
        assert (
            row["caller_trace_id"] == "caller-1" and row["correlation_id"] == "caller-1"
        )
        assert row["http_status"] == 200 and row["kind"] == "http"
        assert row["slowest"][0]["stage"] in {"lookup", "llm_call"}
        doc = trace_store.load_trace(trace_id)
        root = doc["root"]
        assert root["inputs"]["body"] == {"q": "hello", "password": "***redacted***"}
        assert root["inputs"]["query"] == {"verbose": "1"}
        assert root["outputs"]["response"]["item"] == "42"
        assert root["outputs"]["status"] == 200
        folder = trace_config.trace_dir() / row["folder"]
        names = sorted(p.name for p in folder.iterdir())
        assert "_summary.txt" in names and "00-api_request.json" in names
        assert any(n.endswith("-llm_call.json") for n in names)
        assert "lookup" in (folder / "_summary.txt").read_text(encoding="utf-8")
        assert "label" in (folder / "_llm_timing.txt").read_text(encoding="utf-8")

    async def test_sse_route_joins_tokens(self, dev_env, client):
        resp = await client.post("/api/v1/research", json={"query": "q"})
        await drain_pending()
        assert "X-LLM-Usage" not in resp.headers
        doc = trace_store.load_trace(resp.headers["X-Trace-Id"])
        assert doc["content_type"] == "research"
        out = doc["root"]["outputs"]["response"]
        assert out["answer"] == "Hello world" and out["token_events"] == 2
        assert [e["event"] for e in out["events"]] == ["status", "complete"]
        assert doc["summary"]["llm_calls"] == 1

    async def test_persist_rule_and_untraced_paths(self, dev_env, client):
        await client.get("/api/v1/quiet")
        await client.get("/api/v1/health")
        await drain_pending()
        assert _rows() == []

    async def test_failures_are_saved(self, dev_env, client):
        broken = await client.get("/api/v1/broken")
        crash = await client.get("/api/v1/crash")
        await drain_pending()
        assert broken.status_code == 503 and crash.status_code == 500
        rows = {r["endpoint"]: r for r in _rows()}
        assert rows["GET /api/v1/broken"]["status"] == "error"
        crashed = trace_store.load_trace(rows["GET /api/v1/crash"]["trace_id"])
        assert crashed["root"]["error"]["type"] == "RuntimeError"
        assert crashed["http_status"] == 500

    async def test_content_scope_skips_unregistered_routes(
        self, dev_env, client, monkeypatch
    ):
        monkeypatch.setenv("TRACE_SCOPE", "content")
        await client.post("/api/v1/items/1", json={})
        await client.post("/api/v1/research", json={"query": "q"})
        await drain_pending()
        assert [r["content_type"] for r in _rows()] == ["research"]


class TestViewerApi:
    async def test_the_example_key_is_refused(self, dev_env, client, monkeypatch):
        example = "change-me-long-random-string"
        monkeypatch.setenv("TRACE_VIEWER_KEY", example)
        resp = await client.get(
            "/api/v1/traces", headers={"Authorization": f"Bearer {example}"}
        )
        assert resp.status_code == 401

    async def _seed(self, client):
        a = await client.post("/api/v1/items/1", json={"q": "needle in haystack"})
        b = await client.post("/api/v1/research", json={"query": "other"})
        await drain_pending()
        return a.headers["X-Trace-Id"], b.headers["X-Trace-Id"]

    async def test_gates(self, client, dev_env, monkeypatch):
        assert (await client.get("/api/v1/traces")).status_code == 401
        bad = await client.get(
            "/api/v1/traces", headers={"Authorization": "Bearer nope"}
        )
        assert bad.status_code == 401
        malformed = await client.get(
            "/api/v1/traces", headers={"Authorization": "Basic x"}
        )
        assert malformed.status_code == 401
        monkeypatch.setenv("APP_ENV", "production")
        assert (await client.get("/api/v1/traces", headers=AUTH)).status_code == 404
        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.setenv("TRACE_VIEWER_ENABLED", "false")
        assert (await client.get("/api/v1/traces/me", headers=AUTH)).status_code == 404

    async def test_supabase_tokens(self, client, dev_env, monkeypatch):
        monkeypatch.setenv("SUPABASE_JWT_SECRET", "s3cret")
        monkeypatch.setenv("TRACE_VIEWER_EMAILS", "Dev@Example.com, other@example.com")
        exp = datetime.now(timezone.utc) + timedelta(hours=1)

        def bearer(email, **extra):
            claims = {
                "sub": "u1",
                "email": email,
                "aud": "authenticated",
                "exp": exp,
                **extra,
            }
            return {
                "Authorization": "Bearer "
                + jwt.encode(claims, "s3cret", algorithm="HS256")
            }

        ok = await client.get(
            "/api/v1/traces/me",
            headers=bearer("dev@example.com", user_metadata={"full_name": "Dev"}),
        )
        assert ok.json() == {
            "email": "dev@example.com",
            "name": "Dev",
            "org_id": None,
            "via": "supabase",
        }
        denied = await client.get(
            "/api/v1/traces/me", headers=bearer("stranger@example.com")
        )
        assert denied.status_code == 403
        expired = bearer(
            "dev@example.com", exp=datetime.now(timezone.utc) - timedelta(minutes=1)
        )
        assert (await client.get("/api/v1/traces/me", headers=expired)).json()[
            "detail"
        ] == "Token expired"
        forged = {
            "Authorization": "Bearer "
            + jwt.encode({"email": "dev@example.com"}, "wrong", algorithm="HS256")
        }
        assert (
            await client.get("/api/v1/traces/me", headers=forged)
        ).status_code == 401

    async def test_list_get_tree_stages(self, client, dev_env):
        item_id, research_id = await self._seed(client)
        listing = (await client.get("/api/v1/traces", headers=AUTH)).json()
        assert listing["count"] == 2 and listing["backend"] == "local"
        assert [t["trace_id"] for t in listing["traces"]] == [research_id, item_id]
        only = (
            await client.get("/api/v1/traces?content_type=research", headers=AUTH)
        ).json()
        assert [t["trace_id"] for t in only["traces"]] == [research_id]
        by_request = (
            await client.get(f"/api/v1/traces?parent_task_id={item_id}", headers=AUTH)
        ).json()
        assert by_request["count"] == 1
        failed = (await client.get("/api/v1/traces?status=error", headers=AUTH)).json()
        assert failed["count"] == 0

        doc = (await client.get(f"/api/v1/traces/{item_id[:8]}", headers=AUTH)).json()
        assert doc["trace_id"] == item_id
        assert find_spans(doc["root"], "llm_call")
        tree = await client.get(f"/api/v1/traces/{item_id}/tree", headers=AUTH)
        assert tree.text.startswith("POST /api/v1/items/{item_id}")
        stages = (
            await client.get(f"/api/v1/traces/{item_id}/stages", headers=AUTH)
        ).json()
        assert any(f["file"] == "_trace.json" for f in stages["files"])
        assert (
            await client.get("/api/v1/traces/zzzz", headers=AUTH)
        ).status_code == 400
        assert (
            await client.get("/api/v1/traces/abcd1234", headers=AUTH)
        ).status_code == 404
        assert (
            await client.get("/api/v1/traces/abcd1234/tree", headers=AUTH)
        ).status_code == 404
        assert (
            await client.get("/api/v1/traces/abcd1234/stages", headers=AUTH)
        ).status_code == 404
        me = (await client.get("/api/v1/traces/me", headers=AUTH)).json()
        assert me["via"] == "key"

    async def test_search(self, client, dev_env):
        item_id, _ = await self._seed(client)
        found = (
            await client.get("/api/v1/traces/search?q=NEEDLE", headers=AUTH)
        ).json()
        assert found["count"] == 1 and found["scanned_runs"] == 2
        hit = found["results"][0]
        assert hit["trace_id"] == item_id
        assert any("inputs" in m["where"] for m in hit["matches"])
        by_id = (
            await client.get(f"/api/v1/traces/search?q={item_id[:10]}", headers=AUTH)
        ).json()
        assert by_id["results"][0]["matches"][0]["where"] == "index"

    async def test_costs_and_rate_card(self, client, dev_env):
        await self._seed(client)
        report = (await client.get("/api/v1/traces/costs", headers=AUTH)).json()
        assert report["kpis"]["runs"] == 2 and report["kpis"]["llm_calls"] == 2
        assert {r["step"] for r in report["by_step"]} == {
            "lookup",
            "POST /api/v1/research",
        }
        assert report["by_model"][0]["model"] == "gemini-2.5-flash"
        assert report["matrix"]["models"] == ["gemini-2.5-flash"]
        filtered = (
            await client.get(
                "/api/v1/traces/costs?model=nope&bucket=hour", headers=AUTH
            )
        ).json()
        assert filtered["kpis"]["runs"] == 0 and filtered["range"]["bucket"] == "hour"
        bad = await client.get("/api/v1/traces/costs?from=yesterday", headers=AUTH)
        assert bad.status_code == 422
        card = (
            await client.get("/api/v1/traces/rate-card?from=2020-01-01", headers=AUTH)
        ).json()
        assert card["verified_on"] and any(
            r["model"] == "gemini-2.5-pro" for r in card["rows"]
        )
        assert card["unpriced_models"] == []

    async def test_download(self, client, dev_env):
        assert (
            await client.get("/api/v1/traces/download", headers=AUTH)
        ).status_code == 404
        item_id, _ = await self._seed(client)
        one = await client.get(
            f"/api/v1/traces/download?trace_id={item_id}", headers=AUTH
        )
        names = zipfile.ZipFile(io.BytesIO(one.content)).namelist()
        assert any(n.endswith("/_trace.json") for n in names)
        both = await client.get("/api/v1/traces/download", headers=AUTH)
        folders = {
            n.split("/")[0]
            for n in zipfile.ZipFile(io.BytesIO(both.content)).namelist()
        }
        assert len(folders) == 2
        assert (
            await client.get("/api/v1/traces/download?trace_id=..", headers=AUTH)
        ).status_code == 400
