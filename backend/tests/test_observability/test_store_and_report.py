"""Local sink + store (rotation, pruning), text renderers, capture, cost report."""

from __future__ import annotations

import dataclasses
import enum
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import BaseModel

from app.observability import (
    cost_report,
    llm_call,
    span,
    trace_capture,
    trace_config,
    trace_render,
    trace_sink,
    trace_store,
    tracing,
)
from tests.test_observability.conftest import running_trace


def _saved_trace(
    name: str = "POST /x",
    *,
    model: str = "gemini-2.5-flash",
    tokens: int = 1000,
    fail: bool = False,
):
    with running_trace(
        name, content_type="research", persist=tracing.PERSIST_ALWAYS
    ) as trace:
        with span("step") as step:
            with llm_call(
                provider="google", model=model, role="synthesis", temperature=0.3
            ) as call:
                call.record_usage(tokens, tokens // 10)
            if fail:
                step.set_error(RuntimeError("bad step"))
                trace.root.status = tracing.STATUS_ERROR
    assert tracing.flush(trace)
    return trace


class TestSinkAndStore:
    def test_write_read_and_find(self, dev_env):
        trace = _saved_trace()
        folder = trace_config.trace_dir() / trace.folder
        assert trace_sink.FOLDER_RE.match(trace.folder)
        assert (folder / "01-step.json").exists()
        step = json.loads((folder / "01-step.json").read_text(encoding="utf-8"))
        assert step["children"] == ["llm_call"] and step["path"] == "POST /x > step"
        assert (folder / "01.02-llm_call.json").exists()
        assert trace_store.find_row(trace.trace_id[:6])["folder"] == trace.folder
        assert trace_store.find_row("nothex!") is None
        assert trace_store.load_trace(trace.trace_id)["trace_id"] == trace.trace_id
        assert trace_store.read_text(trace.trace_id, "missing.txt") is None

    def test_no_step_files_when_disabled(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_WRITE_PER_RUN_FILE", "false")
        trace = _saved_trace()
        names = {p.name for p in (trace_config.trace_dir() / trace.folder).iterdir()}
        assert names == {"_summary.txt", "_llm_timing.txt", "_trace.json"}

    def test_index_rotation_keeps_rows_readable(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_INDEX_MAX_BYTES", "1024")
        monkeypatch.setenv("TRACE_INDEX_BACKUPS", "2")
        ids = [_saved_trace().trace_id for _ in range(4)]
        index = trace_config.index_file()
        assert index.with_name(index.name + ".1").exists()
        rows = trace_store.iter_index_rows()
        assert [r["trace_id"] for r in rows][-1] == ids[-1]
        monkeypatch.setenv("TRACE_INDEX_BACKUPS", "0")
        _saved_trace()
        assert index.exists()

    def test_pruning_keeps_newest_runs(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_KEEP_RUNS", "2")
        base = trace_config.trace_dir()
        base.mkdir(parents=True)
        for i in range(3):
            (base / f"2020010{i + 1}T000000_old_{i:08x}").mkdir()
        trace = _saved_trace()
        left = sorted(p.name for p in base.iterdir())
        assert len(left) == 2 and trace.folder in left

    def test_corrupt_index_lines_are_skipped(self, dev_env):
        trace = _saved_trace()
        with trace_config.index_file().open("a", encoding="utf-8") as fh:
            fh.write("not json\n\n[1, 2]\n")
        assert [r["trace_id"] for r in trace_store.iter_index_rows()] == [
            trace.trace_id
        ]
        assert trace_store.list_rows(limit=500)[0]["trace_id"] == trace.trace_id

    def test_unreadable_trace_and_bad_folder(self, dev_env):
        trace = _saved_trace()
        (trace_config.trace_dir() / trace.folder / "_trace.json").write_text(
            "{", encoding="utf-8"
        )
        assert trace_store.load_trace(trace.trace_id) is None
        assert trace_store.run_dir({"folder": "../../etc"}) is None
        assert trace_store.search("qqqq")["count"] == 0
        assert trace_store.search("")["count"] == 0


class TestRender:
    def test_tree_and_timing(self, dev_env, monkeypatch):
        monkeypatch.setenv("TRACE_MAX_SPANS", "10")
        trace = _saved_trace(fail=True)
        with running_trace("big") as many:
            for i in range(12):
                with span(f"s{i}", note="x" * 80):
                    pass
        doc = trace.to_dict()
        tree = trace_render.render_tree(doc)
        assert "llm_call role=synthesis model=gemini-2.5-flash" in tree
        assert "! RuntimeError: bad step" in tree
        assert "[ERROR]" in tree
        timing = trace_render.render_llm_timing(doc)
        assert (
            "synthesis" in timing and "TOTAL" in timing and "step > llm_call" in timing
        )
        dropped = many.to_dict()
        assert "spans dropped" in trace_render.render_tree(dropped)
        assert "true totals" in trace_render.render_llm_timing(dropped)

    def test_unpriced_rows_say_so(self, dev_env):
        trace = _saved_trace(model="secret-model")
        assert "noprice" in trace_render.render_llm_timing(trace.to_dict())


class Color(enum.Enum):
    RED = "red"


@dataclasses.dataclass
class Point:
    x: int
    y: int


class Model(BaseModel):
    name: str
    when: datetime


class TestCapture:
    def test_values(self, monkeypatch):
        monkeypatch.setenv("TRACE_MAX_FIELD_CHARS", "100")
        cap = trace_capture.capture
        assert cap("a" * 150).endswith("…[truncated 50 chars]")
        assert cap(b"xyz") == "<3 bytes>"
        assert cap(float("nan")) == "nan"
        assert cap(Color.RED) == "red"
        assert cap(Point(1, 2)) == {"x": 1, "y": 2}
        assert (
            cap(Model(name="n", when=datetime(2026, 1, 1)))["when"]
            == "2026-01-01T00:00:00"
        )
        assert cap(uuid.UUID(int=1)) == "00000000-0000-0000-0000-000000000001"
        assert cap(Path("a/b")) in {"a/b", "a\\b"}
        assert cap(date(2026, 1, 2)) == "2026-01-02"
        assert cap([0.1] * 384) == "<vector[384]>"
        assert cap([str(i) for i in range(60)])[-1] == "…[10 more of 60]"
        assert cap(
            {"API_KEY": "x", "prompt_tokens": 5, "nested": {"authorization": "y"}}
        ) == {
            "API_KEY": "***redacted***",
            "prompt_tokens": 5,
            "nested": {"authorization": "***redacted***"},
        }
        deep: dict = {}
        node = deep
        for _ in range(10):
            node["d"] = {}
            node = node["d"]
        assert isinstance(cap(deep)["d"]["d"]["d"]["d"]["d"]["d"], str)
        assert len(cap({str(i): i for i in range(250)})) == 201
        assert cap(object()).startswith("<object object")

    def test_levels(self):
        summary = trace_capture.capture("x" * 300, level="summary")
        assert summary["len"] == 300 and len(summary["preview"]) == 240
        assert (
            trace_capture.capture(list(range(20)), level="summary")[-1]
            == "…[10 more of 20]"
        )
        assert trace_capture.capture("x", level="off") is None
        assert trace_capture.safe_len(None) is None and trace_capture.safe_len([1]) == 1

    def test_config_parsing(self, monkeypatch):
        monkeypatch.setenv("TRACE_MAX_SPANS", "abc")
        assert trace_config.max_spans() == 500
        monkeypatch.setenv("TRACE_SCOPE", "weird")
        assert trace_config.scope() == "all"
        monkeypatch.setenv("TRACE_CAPTURE_LEVEL", "loud")
        assert trace_config.capture_level() == "full"
        monkeypatch.setenv("TRACE_LOG_SPANS", "maybe")
        assert trace_config.log_spans() is True
        monkeypatch.setenv("TRACE_DIR", "/elsewhere")
        assert trace_config.trace_dir() == Path("/elsewhere")
        monkeypatch.setenv("TRACE_VIEWER_EMAILS", " A@x.io ,, b@y.io ")
        assert trace_config.viewer_emails() == {"a@x.io", "b@y.io"}
        monkeypatch.setenv("ENV", "dev")
        assert trace_config.is_dev_env()

    def test_file_env_fallback(self, monkeypatch, tmp_path):
        monkeypatch.undo()
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".env").write_text("TRACE_FROM_FILE=yes\n", encoding="utf-8")
        trace_config._file_env.cache_clear()
        try:
            assert trace_config.env("TRACE_FROM_FILE") == "yes"
        finally:
            trace_config._file_env.cache_clear()


def _row(
    started: datetime,
    *,
    cost: float,
    model: str = "gemini-2.5-flash",
    step: str = "synthesize",
    status: str = "ok",
    ctype: str = "research",
    unpriced: int = 0,
):
    return {
        "trace_id": uuid.uuid4().hex,
        "endpoint": "POST /api/v1/research",
        "api": "/api/v1/research",
        "content_type": ctype,
        "started_at": started.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "duration_ms": 1000,
        "status": status,
        "user_id": "u1",
        "query": "What is Python?",
        "llm_usage": [
            {
                "step": step,
                "role": "synthesis",
                "provider": "google",
                "model": model,
                "temperature": 0.3,
                "max_tokens": 2048,
                "effort": None,
                "calls": 1,
                "errors": 0,
                "unpriced_calls": unpriced,
                "input_tokens": 1000,
                "output_tokens": 100,
                "cached_input_tokens": 100,
                "cache_write_tokens": 0,
                "reasoning_tokens": 0,
                "cost_usd": cost,
                "total_ms": 1500,
                "max_ms": 1500,
                "latency_hist": [0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0],
            }
        ],
    }


class TestCostReport:
    def test_report_shapes(self):
        now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
        rows = [
            _row(now - timedelta(hours=1), cost=0.5),
            _row(
                now - timedelta(hours=2),
                cost=0.25,
                model="gemini-2.5-pro",
                step="decompose",
                status="error",
            ),
            _row(now - timedelta(days=40), cost=99),
            {"trace_id": "x", "started_at": "garbage"},
        ] + [
            _row(now - timedelta(hours=3), cost=0.01, model=f"m{i}", unpriced=1)
            for i in range(7)
        ]
        report = cost_report.build_cost_report(
            rows, start=now - timedelta(days=1), end=now
        )
        k = report["kpis"]
        assert k["runs"] == 9 and k["llm_calls"] == 9 and k["failed_runs"] == 1
        assert k["cost_usd"] == pytest.approx(0.82)
        assert k["p95_ms"] == 1500 and k["cache_ratio"] == 0.1
        assert (
            report["range"]["bucket"] == "hour"
            and len(report["timeseries"]["buckets"]) == 24
        )
        assert report["timeseries"]["series"][-1]["model"] == "other"
        assert report["by_model"][0]["model"] == "gemini-2.5-flash"
        assert report["by_model"][0]["share"] == pytest.approx(0.5 / 0.82, rel=1e-3)
        assert report["matrix"]["steps"][0] == "synthesize"
        assert report["by_api"][0]["runs"] == 9
        assert report["step_config"][0]["temperature"] == 0.3
        top = report["top_runs"][0]
        assert top["cost_usd"] == 0.5
        assert top["query"] == "What is Python?" and top["user_id"] == "u1"
        assert "session_id" not in top
        assert "research" in report["filters"]["content_types"]

        pro = cost_report.build_cost_report(
            rows,
            start=now - timedelta(days=1),
            end=now,
            provider="gemini",
            model="gemini-2.5-pro",
            content_type="research",
            user_id="u1",
            bucket="day",
        )
        assert pro["kpis"]["runs"] == 1 and pro["range"]["bucket"] == "day"
        none = cost_report.build_cost_report(
            rows, start=now - timedelta(days=1), end=now, content_type="other"
        )
        assert none["kpis"]["runs"] == 0 and none["kpis"]["avg_ms_per_call"] is None

        unpriced = cost_report.unpriced_models(
            rows, start=now - timedelta(days=1), end=now
        )
        assert len(unpriced) == 7 and unpriced[0]["calls"] == 1

    def test_helpers(self):
        assert cost_report.parse_time("2026-12-01", end_of_day=True) == datetime(
            2026, 12, 2, tzinfo=timezone.utc
        )
        assert cost_report.parse_time("2026-12-01T10:00:00Z").hour == 10
        assert cost_report.parse_time("2026-12-01T10:00:00").tzinfo is not None
        assert (
            cost_report.parse_time("nope") is None
            and cost_report.parse_time(None) is None
        )
        assert cost_report.p95_from_hist([0] * 11) is None
        assert cost_report.p95_from_hist([0] * 10 + [3], 500_000) == 500_000
        end = datetime(2026, 12, 17, tzinfo=timezone.utc)
        start, stop = cost_report.default_range(end, end, max_days=31)
        assert stop - start == timedelta(days=1)
        start, _ = cost_report.default_range(end - timedelta(days=90), end, max_days=31)
        assert end - start == timedelta(days=31)
