"""The background refresh of a cached answer (``refresh_research``)."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from app.cache.redis_cache import CacheResult
from app.sources.base import SourceError, SourceResult
from workers import tasks
from workers.celery_app import celery_app

OLD = {"answer": "The old answer [1].", "citations": [{"id": 1}], "sources_used": 3}


class FakeCache:
    def __init__(self) -> None:
        self.data = dict(OLD)
        self.is_fresh = False

    async def get_research(self, query_hash: str) -> CacheResult:
        return CacheResult(data=self.data, ttl_seconds=60, is_fresh=self.is_fresh)

    async def set_research(self, query_hash: str, data: dict) -> None:
        self.data = data


class FakeSource:
    delay = 0.3

    def __init__(self, name: str, *, fails: bool = False, empty: bool = False) -> None:
        self.name = name
        self.fails = fails
        self.empty = empty
        self.asked: list[str] = []

    def is_available(self) -> bool:
        return True

    async def search(self, query: str, max_results: int = 5) -> list[SourceResult]:
        self.asked.append(query)
        await asyncio.sleep(self.delay)
        if self.fails:
            raise SourceError("rate limited")
        if self.empty:
            return []
        return [
            SourceResult(
                title=f"{self.name}: {query}",
                url=f"https://example.org/{self.name}",
                snippet="text",
                source_name=self.name,
            )
        ]


class FakeAnalyzer:
    calls = 0

    async def decompose(self, query: str) -> list[str]:
        type(self).calls += 1
        return ["part one", "part two"]


@pytest.fixture
def world(monkeypatch):
    world = SimpleNamespace(cache=FakeCache(), sources=[], tokens=["A new ", "answer."])

    class Pipeline:
        def __init__(self, **_: object) -> None: ...

        async def process(self, results: list[SourceResult]) -> list[SimpleNamespace]:
            return [
                SimpleNamespace(
                    source_url=r.url, source_title=r.title, source_name=r.source_name
                )
                for r in results
            ]

    class Store:
        collection_name_for_session = staticmethod(lambda session_id: session_id)

        def upsert_chunks(self, name: str, chunks: list) -> int:
            return len(chunks)

    class Retriever:
        def __init__(self, **_: object) -> None: ...

        async def retrieve(self, *, chunks: list, **_: object) -> list:
            return [SimpleNamespace(chunk=c, score=0.5) for c in chunks]

    class Synth:
        async def synthesize(self, query: str, chunks: list):
            for token in world.tokens:
                yield token

    monkeypatch.setattr(FakeAnalyzer, "calls", 0)
    monkeypatch.setattr(tasks.ResearchCache, "from_url", lambda url: world.cache)
    monkeypatch.setattr(
        tasks,
        "_build_source_registry",
        lambda: SimpleNamespace(
            get_available=lambda: world.sources,
            get=lambda name: next((s for s in world.sources if s.name == name), None),
        ),
    )
    monkeypatch.setattr(tasks, "QueryAnalyzer", FakeAnalyzer)
    monkeypatch.setattr(tasks, "EmbeddingGenerator", lambda **_: None)
    monkeypatch.setattr(tasks, "IngestionPipeline", Pipeline)
    monkeypatch.setattr(tasks, "VectorStore", Store)
    monkeypatch.setattr(tasks, "DenseRetriever", lambda **_: None)
    monkeypatch.setattr(tasks, "HybridRetriever", Retriever)
    monkeypatch.setattr(tasks, "Synthesizer", Synth)
    monkeypatch.setattr(celery_app.conf, "task_always_eager", True)
    monkeypatch.setattr(celery_app.conf, "task_eager_propagates", True)
    return world


def _refresh(**options: object) -> dict:
    return tasks.refresh_research.apply(
        kwargs={"query_hash": "a" * 64, "query": "What is a B-tree?", **options}
    ).get()


def test_has_time_for_a_whole_research_run():
    """The global 15 s limit is for quick jobs; every refresh used to hit it."""
    assert tasks.refresh_research.soft_time_limit >= 120
    assert tasks.refresh_research.time_limit > tasks.refresh_research.soft_time_limit


def test_replaces_the_cached_answer(world):
    world.sources = [FakeSource("arxiv"), FakeSource("wikipedia")]
    assert _refresh() == {"ok": True, "sources_used": 4}
    assert world.cache.data["answer"] == "A new answer."
    assert [c["source_name"] for c in world.cache.data["citations"]] == [
        "arxiv",
        "arxiv",
        "wikipedia",
        "wikipedia",
    ]


def test_searches_the_sources_side_by_side(world):
    world.sources = [FakeSource(f"source-{n}") for n in range(6)]
    started = time.perf_counter()
    _refresh()
    # Two sub-queries of 0.3 s each; one source after another would take 3.6 s.
    assert time.perf_counter() - started < 2


def test_a_source_named_many_times_is_searched_once(world):
    world.sources = [FakeSource("arxiv"), FakeSource("wikipedia")]
    _refresh(sources=["arxiv"] * 50)
    assert world.sources[0].asked == ["part one", "part two"]
    assert world.sources[1].asked == []


def test_a_failing_source_is_asked_once_and_the_rest_still_count(world):
    bad = FakeSource("arxiv", fails=True)
    world.sources = [bad, FakeSource("wikipedia")]
    assert _refresh() == {"ok": True, "sources_used": 2}
    assert bad.asked == ["part one"]


@pytest.mark.parametrize(
    ("sources", "tokens", "reason"),
    [
        ([FakeSource("arxiv", empty=True)], ["unused"], "no sources"),
        ([FakeSource("arxiv", fails=True)], ["unused"], "no sources"),
        ([FakeSource("arxiv")], ["  "], "no answer"),
    ],
)
def test_keeps_the_old_answer_when_it_has_nothing_better(
    world, sources, tokens, reason
):
    world.sources, world.tokens = sources, tokens
    result = _refresh()
    assert (result["ok"], result["reason"]) == (False, reason)
    assert world.cache.data == OLD


def test_a_second_refresh_of_the_same_question_does_nothing(world):
    world.sources = [FakeSource("arxiv")]
    world.cache.is_fresh = True
    assert _refresh()["reason"] == "already refreshed"
    assert FakeAnalyzer.calls == 0
