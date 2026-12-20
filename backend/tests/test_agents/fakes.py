"""Test doubles for the research agent: sources, ingestion, storage, a
scripted LLM, retrieval and synthesis."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, Optional, Union
from uuid import UUID

from app.agents.specialists import AgentDeps
from app.agents.state import AgentState
from app.agents.tools import ResearchEnv
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.knowledge.memory import RecallHit
from app.sources.base import SourceAdapter, SourceError, SourceResult
from app.sources.registry import SourceRegistry

NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)

#: Text for a result: either fixed, or built from the query.
TextFor = Union[str, Callable[[str], str]]


def result(source: str, url: str, text: str, title: str = "") -> SourceResult:
    return SourceResult(
        title=title or f"{source} on {url.rsplit('/', 1)[-1]}",
        url=url,
        snippet=text,
        raw_content=text,
        source_name=source,
    )


def chunk(
    source: str = "wikipedia",
    text: str = "PostgreSQL uses MVCC.",
    *,
    url: str = "",
    chunk_id: str = "",
    title: str = "",
) -> Chunk:
    url = (
        url or f"https://{source}.example/{hashlib.md5(text.encode()).hexdigest()[:6]}"
    )
    return Chunk(
        chunk_id=chunk_id or hashlib.md5(f"{url}|{text}".encode()).hexdigest(),
        text=text,
        source_url=url,
        source_name=source,
        source_title=title or f"{source} article",
        chunk_index=0,
        total_chunks=1,
        fetched_at=NOW,
    )


class FakeAdapter(SourceAdapter):
    """Returns *per_query* results for each query; records every call.

    *text* gives the result text (a string, or a function of the query);
    *empty_for* lists queries that find nothing; *error* makes every search
    fail with a ``SourceError``.
    """

    def __init__(
        self,
        name: str,
        *,
        text: TextFor = "",
        per_query: int = 2,
        empty_for: tuple[str, ...] = (),
        error: Optional[str] = None,
        crash: bool = False,
    ) -> None:
        self.name = name
        self.display_name = name.title()
        self._text = text
        self._per_query = per_query
        self._empty_for = {q.lower() for q in empty_for}
        self._error = error
        self._crash = crash
        self.calls: list[str] = []

    async def search(self, query: str, max_results: Optional[int] = None):
        self.calls.append(query)
        if self._crash:
            raise RuntimeError("adapter crashed")
        if self._error:
            raise SourceError(self._error)
        if query.lower() in self._empty_for or self._per_query == 0:
            return []
        text = self._text(query) if callable(self._text) else self._text
        text = text or f"About {query}."
        slug = hashlib.md5(query.lower().encode()).hexdigest()[:8]
        return [
            result(self.name, f"https://{self.name}.example/{slug}-{i}", text)
            for i in range(self._per_query)
        ]

    def is_available(self) -> bool:
        return True


class FakeIngestion:
    """One chunk per result, with the result's text."""

    def __init__(self) -> None:
        self.batches: list[list[SourceResult]] = []

    async def process(self, source_results: list[SourceResult]) -> list[Chunk]:
        self.batches.append(list(source_results))
        return [
            Chunk(
                chunk_id=hashlib.md5(r.url.encode()).hexdigest(),
                text=r.raw_content or r.snippet,
                source_url=r.url,
                source_name=r.source_name,
                source_title=r.title,
                chunk_index=0,
                total_chunks=1,
                fetched_at=NOW,
            )
            for r in source_results
        ]


class FakeStore:
    def __init__(self, *, fail: bool = False) -> None:
        self.upserts: list[tuple[str, int]] = []
        self._fail = fail

    def upsert_chunks(self, collection: str, chunks: list[Chunk]) -> int:
        if self._fail:
            raise RuntimeError("store down")
        self.upserts.append((collection, len(chunks)))
        return len(chunks)


Reply = Union[dict[str, Any], None, Exception, Callable[[str], Any]]


class ScriptedLLM:
    """Answers ``generate_json`` by role.

    Each role has a list of replies used in order; the last one repeats.
    A reply may be a dict, ``None``, an exception (raised) or a function of
    the prompt.
    """

    def __init__(self, **script: Union[Reply, list[Reply]]) -> None:
        self._script = {
            role: list(r) if isinstance(r, list) else [r] for role, r in script.items()
        }
        self.calls: list[dict[str, Any]] = []

    def calls_for(self, role: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["role"] == role]

    async def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = 0.1,
        max_tokens: int = 500,
    ) -> Optional[dict[str, Any]]:
        self.calls.append(
            {
                "role": role,
                "system": system,
                "prompt": prompt,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        replies = self._script.get(role)
        if not replies:
            return None
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            return reply(prompt)
        return reply


class HangingLLM(ScriptedLLM):
    """A scripted LLM whose calls for the given roles never answer."""

    def __init__(self, *hang: str, **script: Union[Reply, list[Reply]]) -> None:
        super().__init__(**script)
        self._hang = set(hang)

    async def generate_json(self, **kwargs: Any) -> Optional[dict[str, Any]]:
        if kwargs.get("role") in self._hang:
            self.calls.append(dict(kwargs))
            await asyncio.sleep(30)
        return await super().generate_json(**kwargs)


class FakeAnalyzer:
    def __init__(self, sub_queries: Optional[list[str]] = None, *, fail: bool = False):
        self._sub = sub_queries
        self._fail = fail
        self.calls: list[str] = []

    async def decompose(self, query: str) -> list[str]:
        self.calls.append(query)
        if self._fail:
            raise RuntimeError("analyzer down")
        return list(self._sub) if self._sub is not None else [query]


class FakeRetriever:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.calls: list[dict[str, Any]] = []

    async def retrieve(self, *, query, session_id, chunks, top_k):
        self.calls.append(
            {"query": query, "session_id": session_id, "n": len(chunks), "k": top_k}
        )
        if self._fail:
            raise RuntimeError("retriever down")
        return [
            RetrievedChunk(
                chunk=c, score=1.0 - i / 100, citation_id=f"{c.source_name}:{i}"
            )
            for i, c in enumerate(chunks[:top_k])
        ]


class FakeSynth:
    def __init__(self, tokens: tuple[str, ...] = ("The ", "answer [1].")) -> None:
        self._tokens = tokens
        self.calls: list[tuple[str, int]] = []
        #: The perspective notes of each call (multi-agent answers).
        self.notes: list[str] = []

    async def synthesize(self, query, chunks, **kwargs):
        self.calls.append((query, len(chunks)))
        self.notes.append(kwargs.get("notes") or "")
        for t in self._tokens:
            yield t


class FakeMemory:
    def __init__(self, hits: list[RecallHit]) -> None:
        self._hits = hits
        self.calls: list[dict[str, Any]] = []

    async def recall(self, *, user_id, query, limit=10, **kwargs):
        self.calls.append({"user_id": user_id, "query": query, "limit": limit})
        return list(self._hits)


def hit(
    chunk_id: str, session_id: str, text: str = "Past note on MVCC.", name: str = "Past"
) -> RecallHit:
    return RecallHit(
        chunk_id=chunk_id,
        text=text,
        source_url=f"https://past.example/{chunk_id}",
        source_title="Past finding",
        source_name="wikipedia",
        session_id=session_id,
        session_name=name,
        researched_at="2026-11-01T00:00:00Z",
        similarity=0.8,
        score=0.8,
    )


def make_env(
    adapters: list[SourceAdapter],
    *,
    allowed: Optional[list[str]] = None,
    memory: Any = None,
    user_id: Optional[UUID] = None,
    llm: Any = None,
    store: Optional[FakeStore] = None,
    ingestion: Optional[FakeIngestion] = None,
    session_id: str = "00000000-0000-0000-0000-000000000001",
) -> ResearchEnv:
    registry = SourceRegistry()
    for a in adapters:
        registry.register(a)
    return ResearchEnv(
        session_id=session_id,
        source_registry=registry,
        ingestion=ingestion or FakeIngestion(),
        vector_store=store or FakeStore(),
        max_results=5,
        allowed_sources=allowed,
        memory=memory,
        user_id=user_id,
        llm=llm,
    )


def make_state(
    query: str = "How does PostgreSQL MVCC work?", **kwargs: Any
) -> AgentState:
    return AgentState(
        session_id=kwargs.pop("session_id", "00000000-0000-0000-0000-000000000001"),
        original_query=query,
        **kwargs,
    )


def make_deps(
    adapters: list[SourceAdapter],
    *,
    llm: Any = None,
    analyzer: Any = None,
    synth: Optional[FakeSynth] = None,
    retriever: Optional[FakeRetriever] = None,
    memory: Any = None,
    store: Optional[FakeStore] = None,
) -> AgentDeps:
    registry = SourceRegistry()
    for a in adapters:
        registry.register(a)
    return AgentDeps(
        source_registry=registry,
        ingestion=FakeIngestion(),
        vector_store=store or FakeStore(),
        retriever=retriever or FakeRetriever(),
        synthesizer=synth or FakeSynth(),
        query_analyzer=analyzer,
        llm=llm,
        memory=memory,
        max_results=5,
        retrieval_top_k=10,
    )


def env_for(deps: AgentDeps, **kwargs: Any) -> ResearchEnv:
    """A coordinator's environment over the same services as *deps*."""
    return ResearchEnv(
        session_id=kwargs.pop("session_id", "00000000-0000-0000-0000-000000000001"),
        source_registry=deps.source_registry,
        ingestion=deps.ingestion,
        vector_store=deps.vector_store,
        max_results=deps.max_results,
        llm=deps.llm,
        memory=deps.memory,
        **kwargs,
    )
