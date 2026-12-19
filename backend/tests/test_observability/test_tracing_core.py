"""Core tracing: the span tree, the two rules, limits and the persist rule."""

from __future__ import annotations

import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.observability import (
    annotate,
    annotate_trace,
    bind_background,
    current_trace_id,
    keep_trace,
    llm_call,
    mark_skipped,
    record_input,
    record_output,
    set_summary,
    span,
    traced,
    with_context,
)
from app.observability import llm_autotrace, request_ids, trace_config, tracing
from tests.test_observability.conftest import find_spans, running_trace, span_names


class TestNoTraceNoWork:
    def test_helpers_are_noops_without_a_trace(self, dev_env):
        assert tracing.current_trace() is None
        with span("anything", x=1) as handle:
            assert not handle
            handle.set_input(a=1)
            handle.set_output(b=2)
            handle.set_attr(c=3)
            handle.mark_skipped("nope")
            handle.set_error(RuntimeError("x"))
        annotate(a=1)
        record_input(a=1)
        record_output(a=1)
        mark_skipped("x")
        keep_trace()
        annotate_trace(a=1)
        set_summary(a=1)
        assert current_trace_id() is None
        with llm_call(provider="google", model="m", role="r") as call:
            assert not call
            call.record_usage(1, 2)
            call.record_response({})
            call.record_result(1)

    def test_traced_functions_call_straight_through(self, dev_env):
        @traced("sync_step")
        def add(a, b):
            return a + b

        @traced("async_step")
        async def mul(a, b):
            return a * b

        @traced("agen_step")
        async def count(n):
            for i in range(n):
                yield i

        async def run():
            return await mul(2, 3), [i async for i in count(3)]

        assert add(1, 2) == 3
        assert asyncio.run(run()) == (6, [0, 1, 2])

    def test_tracing_is_off_outside_dev(self):
        trace, owner = tracing.begin_trace("POST /x")
        assert trace is None and owner is False
        assert not trace_config.tracing_enabled()
        assert not trace_config.viewer_enabled()


class TestSpanTree:
    def test_tree_shape_inputs_outputs_and_attributes(self, dev_env):
        @traced("load", inputs=("path",))
        def load(path, client=None):
            annotate(rows=3, meta={"k": "v"})
            return {"rows": 3}

        @traced("skip_me")
        def skipper():
            mark_skipped("nothing to do")

        with running_trace("POST /api/v1/x", content_type="demo") as trace:
            annotate_trace(user_id="u1", api_key="secret!")
            set_summary(sources_used=2, ignored={"not": "scalar"})
            with span("stage", inputs={"q": "hello"}, depth="quick") as stage:
                stage.set_output(answer="world")
                load("/tmp/x", client=object())
                record_input(extra="in")
                record_output(extra="out")
            skipper()
            keep_trace()

        doc = trace.to_dict()
        assert doc["endpoint"] == "POST /api/v1/x"
        assert doc["content_type"] == "demo"
        assert doc["user_id"] == "u1"
        assert doc["api_key"] == "***redacted***"
        assert doc["status"] == "ok"
        assert doc["span_count"] == 4
        assert doc["summary"]["sources_used"] == 2
        assert "ignored" not in doc["summary"]
        root = doc["root"]
        assert root["seq"] == 0 and root["parent_id"] is None
        stage = root["children"][0]
        assert stage["name"] == "stage" and stage["depth"] == 1
        assert stage["inputs"] == {"q": "hello", "extra": "in"}
        assert stage["outputs"] == {"answer": "world", "extra": "out"}
        assert stage["attributes"] == {"depth": "quick"}
        load_span = stage["children"][0]
        assert load_span["inputs"] == {"path": "/tmp/x"}
        assert load_span["outputs"] == {"result": {"rows": 3}}
        assert load_span["attributes"]["rows"] == 3
        assert load_span["parent_id"] == stage["span_id"]
        assert root["children"][1]["status"] == "skipped"
        assert root["children"][1]["attributes"]["skip_reason"] == "nothing to do"
        assert trace.persist_decision is True  # keep_trace()
        assert [s["stage"] for s in trace.slowest()][:1]

    def test_errors_are_recorded_and_reraised(self, dev_env):
        with pytest.raises(ValueError):
            with running_trace() as trace:
                with span("boom"):
                    raise ValueError("bad input")
        boom = trace.to_dict()["root"]["children"][0]
        assert boom["status"] == "error"
        assert boom["error"]["type"] == "ValueError"
        assert "bad input" in boom["error"]["traceback"]
        assert trace.status == "ok"  # the root itself did not record it
        assert trace.persist_decision is False

    def test_end_trace_with_error_marks_trace(self, dev_env):
        trace, _ = tracing.begin_trace("task")
        tracing.end_trace(trace, error=RuntimeError("x"))
        assert trace.status == "error"
        assert trace.persist_decision is True
        tracing.end_trace(trace)  # second call is a no-op

    def test_http_500_marks_trace_failed(self, dev_env):
        with running_trace() as trace:
            trace.annotate(http_status=503)
        assert trace.status == "error"

    def test_async_traced_and_async_generator(self, dev_env):
        @traced("double")
        async def double(x):
            await asyncio.sleep(0)
            return x * 2

        @traced("stream", inputs=())
        async def stream(n):
            for i in range(n):
                yield i

        async def run():
            with running_trace() as trace:
                assert await double(4) == 8
                items = [i async for i in stream(3)]
            return trace, items

        trace, items = asyncio.run(run())
        assert items == [0, 1, 2]
        root = trace.to_dict()["root"]
        assert [c["name"] for c in root["children"]] == ["double", "stream"]
        assert root["children"][1]["attributes"]["yielded"] == 3

    def test_generator_closed_early_is_recorded(self, dev_env):
        @traced("stream")
        async def stream():
            for i in range(10):
                yield i

        async def run():
            with running_trace() as trace:
                gen = stream()
                await gen.__anext__()
                await gen.aclose()
            return trace

        trace = asyncio.run(run())
        closed = trace.to_dict()["root"]["children"][0]
        assert closed["status"] == "error"
        assert closed["error"]["type"] == "GeneratorExit"

    def test_sync_generators_are_left_alone(self, dev_env):
        @traced("gen")
        def gen():
            yield 1

        with running_trace() as trace:
            assert list(gen()) == [1]
        assert "children" not in trace.to_dict()["root"]

    def test_parallel_asyncio_tasks_are_siblings(self, dev_env):
        @traced("work")
        async def work(i):
            await asyncio.sleep(0.001 * i)
            return i

        async def run():
            with running_trace() as trace:
                with span("fanout"):
                    await asyncio.gather(*(work(i) for i in range(3)))
            return trace

        trace = asyncio.run(run())
        fanout = trace.to_dict()["root"]["children"][0]
        assert [c["name"] for c in fanout["children"]] == ["work"] * 3

    def test_adopt_merges_into_running_trace(self, dev_env):
        with running_trace("outer", content_type="other") as trace:
            inner, owner = tracing.begin_trace(
                "inner",
                content_type="research",
                persist=tracing.PERSIST_ALWAYS,
                attributes={"x": 1},
                correlation_id="abc",
            )
            assert inner is trace and owner is False
            tracing.end_trace(None)
        assert trace.content_type == "research"
        assert trace.persist == tracing.PERSIST_ALWAYS
        assert trace.correlation_id == "abc"
        assert trace.attributes["x"] == 1


class TestLimitsAndUsage:
    def test_span_limit_drops_spans_but_keeps_cost(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_MAX_SPANS", "10")
        with running_trace() as trace:
            for i in range(12):
                with span(f"s{i}"):
                    pass
            with llm_call(
                provider="google", model="gemini-2.5-flash", role="late"
            ) as call:
                assert call  # still a real call: cost must count
                call.record_usage(1000, 100)
        doc = trace.to_dict()
        assert doc["span_count"] == 10
        assert doc["dropped_spans"] == 4
        assert doc["summary"]["llm_calls"] == 1
        assert doc["summary"]["estimated_cost_usd"] > 0
        assert not find_spans(doc["root"], "llm_call")

    def test_merge_usage_and_histograms(self, dev_env):
        with running_trace() as trace:
            trace.record_llm_usage(
                step="a",
                role="r",
                provider="google",
                model="m",
                input_tokens=10,
                output_tokens=5,
                cost_usd=0.5,
                duration_ms=300,
            )
            trace.merge_llm_usage(
                [
                    {
                        "step": "judge",
                        "role": "r",
                        "provider": "google",
                        "model": "m",
                        "calls": 2,
                        "cost_usd": 1.0,
                        "latency_hist": [0] * 11,
                        "max_ms": 9,
                    },
                    {"step": "bad", "calls": 1, "latency_hist": [1, 2]},
                    "not-a-dict",
                ],
                step_prefix="svc:",
            )
        usage = trace.llm_usage()
        assert usage[0]["step"] == "svc:judge" and usage[0]["calls"] == 2
        assert usage[1]["latency_hist"][1] == 1  # 300 ms -> second bucket
        bad = next(g for g in usage if g["step"] == "svc:bad")
        assert bad["latency_hist"] == [0] * 11  # length mismatch skipped
        assert trace.summary()["llm_calls"] == 4
        assert tracing.latency_bucket(10**9) == 10

    def test_persist_rules(self, dev_env):
        with running_trace(persist=tracing.PERSIST_LLM) as quiet:
            pass
        assert quiet.persist_decision is False
        with running_trace(persist=tracing.PERSIST_ALWAYS) as always:
            pass
        assert always.persist_decision is True
        with running_trace() as queued:
            queued.note_queued_task("workers.tasks.x", "id1")
        assert queued.persist_decision is True
        assert queued.to_dict()["queued_tasks"] == 1


class TestThreadsAndBackground:
    def test_with_context_and_run_bound(self, dev_env):
        seen = {}

        def job():
            seen["trace"] = tracing.current_trace()
            with span("in_thread"):
                pass

        with running_trace() as trace:
            t = threading.Thread(target=with_context(job))
            t.start()
            t.join()
        assert seen["trace"] is trace
        assert span_names(trace.to_dict()["root"])[1] == "in_thread"
        assert tracing.run_bound(None, None, lambda: 5) == 5

    def test_threadpool_submit_patch_propagates(self, dev_env):
        assert "ThreadPoolExecutor.submit" in llm_autotrace.install()
        assert llm_autotrace.install() == []  # idempotent
        with running_trace() as trace:
            with ThreadPoolExecutor(max_workers=2) as pool:
                pool.submit(lambda: tracing.current_trace()).result()
                result = pool.submit(lambda: tracing.current_trace()).result()
        assert result is trace
        llm_autotrace.uninstall()
        assert not llm_autotrace.is_installed()

    def test_bind_background_opens_its_own_root(self, dev_env):
        def job(x):
            keep_trace()
            with span("work"):
                return x + 1

        with running_trace("POST /start") as parent:
            runner = bind_background(job, name="hydrate")
        assert runner(1) == 2
        rows = (trace_config.index_file()).read_text(encoding="utf-8").splitlines()
        row = json.loads(rows[-1])
        assert row["endpoint"] == "hydrate"
        assert row["origin_trace_id"] == parent.trace_id
        assert row["kind"] == "background"

    def test_detached_hides_the_running_trace(self, dev_env):
        with running_trace():
            with tracing.detached():
                assert tracing.current_trace() is None
            assert tracing.current_trace() is not None

    def test_chain_ids(self, dev_env):
        assert tracing.chain_ids(None) == (None, None)
        with running_trace(attributes={"origin_trace_id": "first"}) as trace:
            assert tracing.chain_ids(trace) == ("first", "first")


class TestRequestIds:
    def test_begin_end_and_labels(self):
        ids = request_ids.begin("caller-1", trace_id="a" * 32)
        assert request_ids.trace_id() == "a" * 32
        assert request_ids.caller_id() == "caller-1"
        assert request_ids.call_ids_label() == f"[{'a' * 32}][from caller-1]"
        request_ids.end(ids)
        assert request_ids.trace_id() is None
        assert request_ids.call_ids_label() == "-"

    def test_validation(self):
        assert request_ids.valid_correlation_id("bad id!") is None
        assert request_ids.valid_correlation_id(" ok:1.2-3_4 ") == "ok:1.2-3_4"
        assert request_ids.valid_correlation_id(None) is None
        assert request_ids.valid_trace_id("abcd")
        assert not request_ids.valid_trace_id("../etc")

    def test_log_record_factory(self, caplog):
        import logging

        request_ids.install_log_record_factory()
        request_ids.install_log_record_factory()
        ids = request_ids.begin(None)
        with caplog.at_level(logging.INFO):
            logging.getLogger("t").info("hello")
        request_ids.end(ids)
        assert caplog.records[-1].call_ids == f"[{ids.trace_id}]"
