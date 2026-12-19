from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
from celery import chord

from app.ingestion.chunker import Chunk
from app.sources.base import SourceAdapter, SourceError, SourceResult
from app.sources.registry import SourceRegistry
from workers.celery_app import celery_app


class FakeAdapter(SourceAdapter):
    name = "fake"
    display_name = "Fake"

    async def search(
        self, query: str, max_results: int | None = None
    ) -> list[SourceResult]:
        out = [
            SourceResult(
                title=f"Result for {query}",
                url=f"https://example.com/{query}",
                snippet="snippet",
                source_name=self.name,
            )
        ]
        return out[: max_results or len(out)]

    def is_available(self) -> bool:
        return True


class FailingAdapter(SourceAdapter):
    name = "failing"
    display_name = "Failing"

    async def search(
        self, query: str, max_results: int | None = None
    ) -> list[SourceResult]:
        raise RuntimeError("boom")

    def is_available(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def eager_mode():
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True
    yield


def test_chord_search_and_process_results_eager_mode():
    registry = SourceRegistry()
    registry.register(FakeAdapter())

    async def fake_process(source_results):
        assert len(source_results) >= 1
        return [
            Chunk(
                chunk_id="c1",
                text="chunk text",
                source_url=source_results[0].url,
                source_name=source_results[0].source_name,
                source_title=source_results[0].title,
                chunk_index=0,
                total_chunks=1,
                fetched_at=datetime.now(timezone.utc),
                embedding=[0.1] * 384,
            )
        ]

    fake_pipeline = MagicMock()
    fake_pipeline.process = fake_process

    fake_store = MagicMock()
    fake_store.upsert_chunks = MagicMock(return_value=1)

    with (
        patch("workers.tasks._build_source_registry", return_value=registry),
        patch(
            "workers.callbacks._build_ingestion_pipeline", return_value=fake_pipeline
        ),
        patch("workers.callbacks._build_vector_store", return_value=fake_store),
    ):
        header = [
            celery_app.signature(
                "workers.tasks.search_source",
                kwargs={
                    "source_name": "fake",
                    "sub_queries": ["q1", "q2"],
                    "max_results": 3,
                },
            )
        ]
        callback = celery_app.signature(
            "workers.callbacks.process_results",
            kwargs={"session_id": "session_test"},
        )

        result = chord(header)(callback).get(timeout=5)

    assert result["session_id"] == "session_test"
    assert result["sources_used"] >= 1
    assert isinstance(result["chunks"], list)
    assert result["chunks"][0]["chunk_id"] == "c1"
    assert result["source_counts"]["fake"] >= 1
    stats = result["source_stats"]["fake"]
    assert stats["results"] == 2
    assert stats["error"] is None
    assert isinstance(stats["latency_ms"], int)
    assert fake_store.upsert_chunks.called


def test_celery_app_config_has_expected_limits_and_routes():
    assert celery_app.conf.task_soft_time_limit == 15
    assert celery_app.conf.task_time_limit == 20
    assert celery_app.conf.worker_prefetch_multiplier == 1
    assert celery_app.conf.task_acks_late is True

    routes = dict(celery_app.conf.task_routes or {})
    assert routes["workers.tasks.search_source"]["queue"] == "search"
    assert routes["workers.callbacks.process_results"]["queue"] == "ingestion"


def test_search_source_retries_on_exception():
    registry = SourceRegistry()
    registry.register(FailingAdapter())

    with patch("workers.tasks._build_source_registry", return_value=registry):
        # In eager mode, Celery raises Retry immediately when self.retry is called.
        with pytest.raises(Exception) as excinfo:
            celery_app.tasks["workers.tasks.search_source"].apply(
                kwargs={
                    "source_name": "failing",
                    "sub_queries": ["q"],
                    "max_results": 3,
                }
            ).get()

    assert "Retry" in excinfo.exconly() or "boom" in excinfo.exconly()


class BlockedAdapter(SourceAdapter):
    name = "blocked"
    display_name = "Blocked"

    def __init__(self) -> None:
        self.calls = 0

    async def search(
        self, query: str, max_results: int | None = None
    ) -> list[SourceResult]:
        self.calls += 1
        raise SourceError("blocked (HTTP 403)")

    def is_available(self) -> bool:
        return True


class OfflineAdapter(FakeAdapter):
    name = "offline"

    def is_available(self) -> bool:
        return False

    def unavailable_reason(self) -> str | None:
        return "needs an API key"


def _run_search(source_name: str, sub_queries: list[str]) -> dict:
    return (
        celery_app.tasks["workers.tasks.search_source"]
        .apply(
            kwargs={
                "source_name": source_name,
                "sub_queries": sub_queries,
                "max_results": 3,
            }
        )
        .get()
    )


def test_search_source_reports_source_error_without_retry():
    registry = SourceRegistry()
    adapter = BlockedAdapter()
    registry.register(adapter)

    with patch("workers.tasks._build_source_registry", return_value=registry):
        out = _run_search("blocked", ["q1", "q2", "q3"])

    assert out["results"] == []
    assert out["error"] == "blocked (HTTP 403)"
    assert isinstance(out["latency_ms"], int)
    # Stops at the first refusal instead of hammering the source.
    assert adapter.calls == 1


def test_search_source_reports_unavailable_reason():
    registry = SourceRegistry()
    registry.register(OfflineAdapter())

    with patch("workers.tasks._build_source_registry", return_value=registry):
        out = _run_search("offline", ["q"])
        unknown = _run_search("missing", ["q"])

    assert out["error"] == "needs an API key"
    assert unknown["error"] == "unknown source"


def test_process_results_builds_source_stats_for_failed_sources():
    task = celery_app.tasks["workers.callbacks.process_results"]
    result = task.apply(
        args=[
            [
                {
                    "source": "blocked",
                    "results": [],
                    "error": "blocked (HTTP 403)",
                    "latency_ms": 120,
                },
                {"source": "empty", "results": [], "error": None, "latency_ms": 80},
            ]
        ],
        kwargs={"session_id": "s1"},
    ).get()

    assert result["source_stats"] == {
        "blocked": {"results": 0, "latency_ms": 120, "error": "blocked (HTTP 403)"},
        "empty": {"results": 0, "latency_ms": 80, "error": None},
    }
    assert result["errors"] == ["blocked: blocked (HTTP 403)"]


class SlowAdapter(SourceAdapter):
    """Returns one result, then hits the task's soft time limit."""

    name = "slow"
    display_name = "Slow"

    def __init__(self) -> None:
        self.calls = 0

    async def search(
        self, query: str, max_results: int | None = None
    ) -> list[SourceResult]:
        from celery.exceptions import SoftTimeLimitExceeded

        self.calls += 1
        if self.calls > 1:
            raise SoftTimeLimitExceeded()
        return [
            SourceResult(
                title="first",
                url="https://example.com/first",
                snippet="s",
                source_name=self.name,
            )
        ]

    def is_available(self) -> bool:
        return True


def test_search_source_time_limit_keeps_partial_results():
    registry = SourceRegistry()
    registry.register(SlowAdapter())

    with patch("workers.tasks._build_source_registry", return_value=registry):
        out = _run_search("slow", ["q1", "q2", "q3"])

    assert [r["title"] for r in out["results"]] == ["first"]
    assert out["error"] == "timed out (partial results)"
    assert isinstance(out["latency_ms"], int)


def test_search_source_has_room_for_sequential_sub_queries():
    task = celery_app.tasks["workers.tasks.search_source"]
    assert task.soft_time_limit == 40
    assert task.time_limit == 50
