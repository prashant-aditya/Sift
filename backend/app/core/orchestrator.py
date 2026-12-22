"""Research pipeline orchestration engine.

Coordinates query decomposition, multi-source search, ingestion, vector storage,
retrieval, and LLM synthesis into a single streaming SSE pipeline.  Each stage
yields structured SSE-compatible dicts consumed by ``EventSourceResponse``.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

import httpx

from app.cache.redis_cache import ResearchCache
from app.config import get_settings
from app.core.llm_timeouts import TIMEOUT_MESSAGE, LLMTimeoutError
from app.core.prompts import NO_SOURCES_RESPONSE
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from app.db.models import DEFAULT_SESSION_NAME, session_title_from_query
from app.db.vector_store import VectorStore
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.ingestion.embedder import EmbeddingGenerator
from app.ingestion.pipeline import IngestionPipeline
from app.observability import (
    annotate,
    annotate_trace,
    bind_background,
    set_summary,
    span,
    traced,
)
from app.observability.tracing import PERSIST_ALWAYS
from app.retrieval.dense import DenseRetriever
from app.retrieval.hybrid_retriever import HybridRetriever
from app.sources.base import SourceAdapter, SourceResult
from app.sources.registry import SourceRegistry
from app.sources.search import safe_search

logger = logging.getLogger(__name__)

DEPTH_CONFIG: dict[str, dict[str, int]] = {
    "quick": {"max_results_per_source": 3, "retrieval_top_k": 10},
    "standard": {"max_results_per_source": 5, "retrieval_top_k": 15},
    "deep": {"max_results_per_source": 10, "retrieval_top_k": 20},
}


@dataclass
class FanOut:
    """What one source fan-out produced.

    ``source_stats`` maps each searched source to
    ``{"results": int, "latency_ms": int, "error": str | None}``: one entry
    per source, so every source gets exactly one terminal SSE event.
    """

    results: list[SourceResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    chunks: list[Chunk] | None = None
    source_stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    sources_used: int = 0


FAILED_MESSAGE = "Research failed on the server. Please try again."
MODEL_BUSY_MESSAGE = (
    "The AI model is over its usage limit right now. Please try again in a minute."
)
MODEL_FAILED_MESSAGE = (
    "The AI model couldn't write an answer right now. Please try again."
)


def _model_status(exc: BaseException) -> Optional[int]:
    """The HTTP status of a failed call to a model (Gemini or NVIDIA), or
    ``None`` when *exc* didn't come from a model."""
    from google.genai import errors as genai_errors

    if isinstance(exc, genai_errors.APIError):
        return int(exc.code or 0) or 500
    if isinstance(exc, httpx.HTTPStatusError):
        model_host = httpx.URL(get_settings().nvidia_base_url).host
        if exc.request.url.host == model_host:
            return exc.response.status_code
    return None


def failure_reason(exc: BaseException) -> tuple[str, str]:
    """``(code, message)`` for the ``error`` event that ends a failed run.

    The message is written for the reader; the code lets the client tell a
    busy model (try again later) from a broken server.
    """
    if isinstance(exc, LLMTimeoutError):
        return "model_timeout", TIMEOUT_MESSAGE
    status = _model_status(exc)
    if status == 429:
        return "model_rate_limited", MODEL_BUSY_MESSAGE
    if status is not None:
        return "model_unavailable", MODEL_FAILED_MESSAGE
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout", TIMEOUT_MESSAGE
    return "server_error", FAILED_MESSAGE


async def _guarded(
    events: AsyncGenerator[dict[str, str], None], *, session_id: str
) -> AsyncGenerator[dict[str, str], None]:
    """Pass events through; an unexpected failure ends the stream with an
    ``error`` event instead of a broken connection.

    ``complete`` gains ``latency_ms``: the run's time from here to the end.
    """
    started = time.perf_counter()
    try:
        async for ev in events:
            if ev.get("event") == "complete":
                data = json.loads(ev["data"])
                data.setdefault(
                    "latency_ms", int((time.perf_counter() - started) * 1000)
                )
                ev = _sse_event("complete", data)
            yield ev
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        code, message = failure_reason(exc)
        if code == "server_error":
            logger.exception("Research pipeline failed session=%s", session_id)
        else:
            logger.error(
                "Research pipeline failed session=%s (%s): %s: %s",
                session_id,
                code,
                type(exc).__name__,
                str(exc)[:300],
            )
        yield _sse_event(
            "error", {"message": message, "code": code, "session_id": session_id}
        )


def _source_events(stats: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    """One terminal event per searched source: ``source_error`` when it
    failed without results, otherwise ``source_complete`` (results may be 0)."""
    events: list[dict[str, str]] = []
    for name, st in stats.items():
        if not st.get("results") and st.get("error"):
            events.append(
                _sse_event("source_error", {"source": name, "error": st["error"]})
            )
        else:
            events.append(
                _sse_event(
                    "source_complete",
                    {
                        "source": name,
                        "results_count": int(st.get("results") or 0),
                        "latency_ms": int(st.get("latency_ms") or 0),
                    },
                )
            )
    return events


def _sse_event(event: str, data: dict[str, Any]) -> dict[str, str]:
    """Build an SSE-compatible dict for sse-starlette's ``EventSourceResponse``."""
    return {"event": event, "data": json.dumps(data)}


def _build_frontend_citations(relevant: list[RetrievedChunk]) -> list[dict[str, Any]]:
    """Normalize retrieved chunks into the citation shape expected by the frontend.

    Frontend `Citation` shape (matches mock data):
      - id: number
      - title: string
      - url: string
      - source_name: string
      - relevance_score: number

    We intentionally emit `url` (not `source_url`) to prevent client-side
    `undefined.slice(...)` crashes.
    """
    citations: list[dict[str, Any]] = []
    for idx, rc in enumerate(relevant, start=1):
        url = rc.chunk.source_url or ""
        title = rc.chunk.source_title or url or "Untitled source"
        source_name = rc.chunk.source_name or "unknown"

        citations.append(
            {
                "id": idx,
                "title": title,
                "url": url,
                "source_name": source_name,
                "relevance_score": float(rc.score),
            }
        )
    return citations


class ResearchOrchestrator:
    """Orchestrates the full 7-step research pipeline, yielding SSE events.

    Parameters
    ----------
    query_analyzer:
        Decomposes user queries into focused sub-queries.
    source_registry:
        Provides access to registered source adapters.
    ingestion_pipeline:
        Extracts, chunks, and embeds source content.
    vector_store:
        Stores and retrieves chunks via cosine similarity.
    embedder:
        Generates query embeddings for retrieval.
    synthesizer:
        Streams cited answers from retrieved chunks via LLM.
    """

    def __init__(
        self,
        query_analyzer: QueryAnalyzer,
        source_registry: SourceRegistry,
        ingestion_pipeline: IngestionPipeline,
        vector_store: VectorStore,
        embedder: EmbeddingGenerator,
        synthesizer: Synthesizer,
        retriever: HybridRetriever | None = None,
        celery_app: Any | None = None,
        cache: ResearchCache | None = None,
        db_sessionmaker: Any | None = None,
        knowledge_updater: Any | None = None,
        agent_llm: Any | None = None,
        agent_memory: Any | None = None,
    ) -> None:
        self._knowledge_updater = knowledge_updater
        # Deep research (the ReAct agent): its reasoning model and the
        # cross-session memory its recall tool reads. Built on first use
        # when not given.
        self._agent_llm = agent_llm
        self._agent_memory = agent_memory
        # In-process knowledge updates still running (fallback when Celery is
        # unavailable); held so they are not garbage-collected mid-flight.
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._query_analyzer = query_analyzer
        self._source_registry = source_registry
        self._ingestion_pipeline = ingestion_pipeline
        self._vector_store = vector_store
        self._embedder = embedder
        self._synthesizer = synthesizer
        self._celery_app = celery_app
        self._cache = cache
        self._db_sessionmaker = db_sessionmaker
        self._retriever = retriever or HybridRetriever(
            dense=DenseRetriever(vector_store=vector_store, embedder=embedder)
        )

    @traced("db.persist_session", inputs=("session_id",), output=False)
    async def _persist_session(
        self,
        session_id: str,
        *,
        user_id: UUID | None = None,
        tags: Optional[list[str]] = None,
        name: Optional[str] = None,
    ) -> None:
        if self._db_sessionmaker is None:
            return
        try:
            from sqlalchemy import select

            from app.db.models import ResearchSession

            sid = UUID(session_id)
            async with self._db_sessionmaker() as db:
                existing = (
                    await db.execute(
                        select(ResearchSession).where(ResearchSession.id == sid)
                    )
                ).scalar_one_or_none()
                if existing is None:
                    session = ResearchSession(
                        id=sid, user_id=user_id, tags=list(tags or [])
                    )
                    if name:
                        session.name = name[:255]
                    db.add(session)
                    await db.commit()
                elif user_id is not None and existing.user_id is None:
                    existing.user_id = user_id
                    await db.commit()
        except Exception:
            logger.exception("Failed to persist research session")

    @traced("db.persist_turn", inputs=("session_id", "metrics"), output=False)
    async def _persist_turn(
        self,
        *,
        session_id: str,
        user_id: UUID | None = None,
        query: str,
        answer: str,
        citations: list[dict[str, Any]],
        metrics: dict[str, Any],
    ) -> str | None:
        """Save the turn; returns its id, or ``None`` when nothing was saved."""
        if self._db_sessionmaker is None:
            return None
        try:
            from app.db.models import ResearchTurn

            sid = UUID(session_id)
            turn_id = uuid.uuid4()
            async with self._db_sessionmaker() as db:
                # Best-effort session updates: ownership, a title from the first
                # question, and activity time. If the session row does not exist
                # yet, it will be created by _persist_session().
                try:
                    from app.db.models import ResearchSession

                    session = await db.get(ResearchSession, sid)
                    if session is not None:
                        if user_id is not None and session.user_id is None:
                            session.user_id = user_id
                        if session.name in ("", DEFAULT_SESSION_NAME):
                            session.name = session_title_from_query(query)
                        session.updated_at = datetime.now(timezone.utc)
                except Exception:
                    # Never block the request on a failed session update.
                    pass

                db.add(
                    ResearchTurn(
                        id=turn_id,
                        session_id=sid,
                        query=query,
                        answer=answer,
                        citations=citations,
                        metrics=metrics,
                    )
                )
                await db.commit()
            return str(turn_id)
        except Exception:
            logger.exception("Failed to persist research turn")
            return None

    def _schedule_knowledge_update(
        self,
        *,
        turn_id: str | None,
        user_id: UUID | None,
        session_id: str,
        query: str,
        answer: str,
    ) -> None:
        """Queue entity extraction for a saved, signed-in turn.

        Runs on the Celery ``ingestion`` queue; in-process when Celery is not
        configured or the enqueue fails.  Never raises: the research response
        has already been sent.
        """
        text = (answer or "").strip()
        if (
            user_id is None
            or turn_id is None
            or not text
            or text == NO_SOURCES_RESPONSE.strip()
            or not get_settings().knowledge_extraction_enabled
        ):
            return

        kwargs = {
            "user_id": str(user_id),
            "session_id": session_id,
            "query": query,
            "answer": text,
        }
        with span("enqueue_knowledge_update") as step:
            if self._celery_app is not None:
                try:
                    self._celery_app.signature(
                        "workers.tasks.extract_knowledge",
                        kwargs=kwargs,
                        queue="ingestion",
                    ).apply_async()
                    step.set_attr(mode="celery")
                    return
                except Exception as exc:
                    step.set_error(exc)
                    logger.exception("Failed to enqueue knowledge update")

            if self._knowledge_updater is None:
                step.set_attr(mode="skipped")
                return
            step.set_attr(mode="inline")
            # The request's trace may end before this does, so it gets a trace
            # of its own (linked to the request) and a fresh context.
            update = bind_background(
                self._update_knowledge,
                name="knowledge_update",
                content_type="knowledge_update",
                persist=PERSIST_ALWAYS,
            )
            task = asyncio.get_running_loop().create_task(
                self._run_knowledge_update(update, kwargs),
                context=contextvars.Context(),
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)

    async def _update_knowledge(self, **kwargs: str) -> None:
        await self._knowledge_updater.process_turn(**kwargs)

    async def _run_knowledge_update(
        self, update: Callable[..., Awaitable[None]], kwargs: dict[str, str]
    ) -> None:
        try:
            await update(**kwargs)
        except Exception:
            logger.exception(
                "In-process knowledge update failed session=%s", kwargs["session_id"]
            )

    async def drain_background_tasks(self) -> None:
        """Wait for in-process knowledge updates (tests and shutdown)."""
        while self._background_tasks:
            await asyncio.gather(*list(self._background_tasks))

    async def followup(
        self,
        *,
        session_id: str,
        query: str,
        augmented_query: str,
        user_id: UUID | None = None,
        sources: Optional[list[str]] = None,
        depth: str = "standard",
    ) -> AsyncGenerator[dict[str, str], None]:
        """Run the research pipeline for an existing session (follow-up).

        Differences vs ``research``:
        - Uses the existing *session_id* (reuses the session-scoped Chroma collection)
        - Skips Tier-1 cache (the augmented query is inherently session-specific)
        - Persists the turn with the *original* query, while using *augmented_query*
          for retrieval/synthesis.
        """
        await self._persist_session(session_id, user_id=user_id)
        async for ev in _guarded(
            self._run_pipeline(
                session_id=session_id,
                query=query,
                pipeline_query=augmented_query,
                sources=sources,
                depth=depth,
                enable_cache=False,
                user_id=user_id,
            ),
            session_id=session_id,
        ):
            yield ev

    async def _stream_cached_result(
        self, *, session_id: str, cached: dict[str, Any]
    ) -> AsyncGenerator[dict[str, str], None]:
        yield _sse_event("status", {"phase": "cached", "session_id": session_id})
        answer = str(cached.get("answer") or "")
        if answer:
            yield _sse_event("token", {"content": answer})

        complete_data: dict[str, Any] = {
            "session_id": session_id,
            "sources_used": int(cached.get("sources_used") or 0),
            "citations": cached.get("citations") or [],
        }
        if cached.get("errors"):
            complete_data["errors"] = cached["errors"]
        yield _sse_event("complete", complete_data)

    async def research(
        self,
        query: str,
        sources: Optional[list[str]] = None,
        depth: str = "standard",
        *,
        user_id: UUID | None = None,
        tags: Optional[list[str]] = None,
        session_name: Optional[str] = None,
    ) -> AsyncGenerator[dict[str, str], None]:
        """Execute the 7-step research pipeline as an SSE event stream.

        Yields dicts with ``event`` and ``data`` keys suitable for
        ``sse_starlette.EventSourceResponse``. ``tags`` and ``session_name``
        are set on the new session (a suggestion that was run: tagged
        ``proactive`` and named after the suggestion).

        Steps
        -----
        1. Decompose query into focused sub-queries
        2. Fan-out searches across sources via ``asyncio.gather``
        3. Ingest and embed source results
        4. Store embedded chunks in ChromaDB
        5. Retrieve top-K chunks via vector similarity
        6. Stream synthesis via LLM
        7. Yield completion event with ``session_id`` and citations
        """
        session_id = str(uuid.uuid4())
        await self._persist_session(
            session_id, user_id=user_id, tags=tags, name=session_name
        )
        failed = False
        async for ev in _guarded(
            self._run_pipeline(
                session_id=session_id,
                query=query,
                pipeline_query=query,
                sources=sources,
                depth=depth,
                enable_cache=True,
                user_id=user_id,
            ),
            session_id=session_id,
        ):
            failed = failed or ev.get("event") == "error"
            yield ev
        if failed:
            await self._discard_if_empty(session_id)

    async def _discard_if_empty(self, session_id: str) -> None:
        """Delete a new session whose first question failed before any turn
        was saved, so the history doesn't fill with empty sessions."""
        if self._db_sessionmaker is None:
            return
        try:
            from sqlalchemy import delete, exists, select

            from app.db.models import ResearchSession, ResearchTurn

            sid = UUID(session_id)
            async with self._db_sessionmaker() as db:
                has_turns = (
                    await db.execute(
                        select(exists().where(ResearchTurn.session_id == sid))
                    )
                ).scalar()
                if has_turns:
                    return
                await db.execute(
                    delete(ResearchSession).where(ResearchSession.id == sid)
                )
                await db.commit()
        except Exception:
            logger.exception("Failed to discard empty session %s", session_id)
            return
        try:
            self._vector_store.delete_session(session_id)
        except Exception:
            logger.warning("Failed to drop the vectors of session %s", session_id)
        annotate(discarded_empty_session=True)

    async def _run_pipeline(
        self,
        *,
        session_id: str,
        query: str,
        pipeline_query: str,
        sources: Optional[list[str]],
        depth: str,
        enable_cache: bool,
        user_id: UUID | None,
    ) -> AsyncGenerator[dict[str, str], None]:
        config = DEPTH_CONFIG.get(depth, DEPTH_CONFIG["standard"])
        query_hash = ResearchCache.hash_query(pipeline_query)
        start = time.perf_counter()
        # query: the runs list title in Traces-ui (the full text is in the root
        # span's inputs).
        annotate_trace(session_id=session_id, depth=depth, query=str(query or "")[:160])
        set_summary(depth=depth, cached=False)

        # Deep research: the agent plans, searches, checks and decides when
        # to answer. It always researches afresh (no cached answers).
        if depth == "deep" and get_settings().agent_mode_enabled:
            async for ev in self._run_agent_pipeline(
                session_id=session_id,
                query=query,
                pipeline_query=pipeline_query,
                sources=sources,
                enable_cache=enable_cache,
                user_id=user_id,
                start=start,
            ):
                yield ev
            return

        # --- Cache check (Tier 1) ---
        if enable_cache and self._cache is not None:
            with span("cache_lookup", query_hash=query_hash[:16]) as lookup:
                try:
                    cache_result = await self._cache.get_research(query_hash)
                except Exception as exc:
                    lookup.set_attr(cache_error=f"{type(exc).__name__}: {exc}")
                    cache_result = None
                lookup.set_attr(
                    hit=cache_result is not None,
                    fresh=bool(cache_result is not None and cache_result.is_fresh),
                )

            if cache_result is not None and cache_result.is_fresh:
                set_summary(cached=True)
                cached_citations = cache_result.data.get("citations") or []
                cached_answer = str(cache_result.data.get("answer") or "")
                cached_sources_used = int(cache_result.data.get("sources_used") or 0)
                turn_id = await self._persist_turn(
                    session_id=session_id,
                    user_id=user_id,
                    query=query,
                    answer=cached_answer,
                    citations=cached_citations,
                    metrics={
                        "depth": depth,
                        "cached": True,
                        "sources_used": cached_sources_used,
                        "duration_ms": int((time.perf_counter() - start) * 1000),
                    },
                )
                async for ev in self._stream_cached_result(
                    session_id=session_id, cached=cache_result.data
                ):
                    yield ev
                self._schedule_knowledge_update(
                    turn_id=turn_id,
                    user_id=user_id,
                    session_id=session_id,
                    query=query,
                    answer=cached_answer,
                )
                return

            if cache_result is not None and not cache_result.is_fresh:
                set_summary(cached=True, stale=True)
                cached_citations = cache_result.data.get("citations") or []
                cached_answer = str(cache_result.data.get("answer") or "")
                cached_sources_used = int(cache_result.data.get("sources_used") or 0)
                turn_id = await self._persist_turn(
                    session_id=session_id,
                    user_id=user_id,
                    query=query,
                    answer=cached_answer,
                    citations=cached_citations,
                    metrics={
                        "depth": depth,
                        "cached": True,
                        "stale": True,
                        "sources_used": cached_sources_used,
                        "duration_ms": int((time.perf_counter() - start) * 1000),
                    },
                )
                async for ev in self._stream_cached_result(
                    session_id=session_id, cached=cache_result.data
                ):
                    yield ev
                self._schedule_knowledge_update(
                    turn_id=turn_id,
                    user_id=user_id,
                    session_id=session_id,
                    query=query,
                    answer=cached_answer,
                )

                if self._celery_app is not None:
                    with span("enqueue_refresh"):
                        try:
                            self._celery_app.signature(
                                "workers.tasks.refresh_research",
                                kwargs={
                                    "query_hash": query_hash,
                                    "query": pipeline_query,
                                    "sources": sources,
                                    "depth": depth,
                                },
                                queue="ingestion",
                            ).apply_async()
                        except Exception:
                            logger.exception("Failed to enqueue cache refresh")
                return

        # --- Step 1: Analyze query → sub-queries ---
        yield _sse_event("status", {"phase": "decomposing", "session_id": session_id})
        sub_queries = await self._query_analyzer.decompose(pipeline_query)
        set_summary(sub_queries=len(sub_queries))
        yield _sse_event(
            "status",
            {
                "phase": "decomposed",
                "sub_queries": sub_queries,
            },
        )

        # --- Step 2: Fan-out searches across sources ---
        adapters = self._resolve_adapters(sources)
        if not adapters:
            set_summary(sources_used=0, no_sources=True)
            await self._persist_turn(
                session_id=session_id,
                user_id=user_id,
                query=query,
                answer="",
                citations=[],
                metrics={
                    "depth": depth,
                    "cached": False,
                    "sources_used": 0,
                    "errors": ["No available sources"],
                    "duration_ms": int((time.perf_counter() - start) * 1000),
                },
            )
            yield _sse_event(
                "complete",
                {
                    "session_id": session_id,
                    "sources_used": 0,
                    "citations": [],
                    "errors": ["No available sources"],
                },
            )
            return

        yield _sse_event(
            "status",
            {
                "phase": "searching",
                "sources_active": len(adapters),
                "sub_queries_count": len(sub_queries),
            },
        )
        searched = {a.name for a in adapters}
        for name, reason in self._unavailable_requested(sources):
            if name not in searched:
                yield _sse_event("source_error", {"source": name, "error": reason})

        fan = await self._fan_out_searches(
            adapters,
            sub_queries,
            config["max_results_per_source"],
            session_id=session_id,
        )
        flat_results = fan.results
        source_errors = fan.errors
        chunks = fan.chunks
        sources_used = fan.sources_used
        source_metrics = fan.source_stats or None

        for ev in _source_events(fan.source_stats):
            yield ev

        if (sources_used or len(flat_results)) == 0:
            set_summary(sources_used=0, source_errors=len(source_errors))
            await self._persist_turn(
                session_id=session_id,
                user_id=user_id,
                query=query,
                answer="",
                citations=[],
                metrics={
                    "depth": depth,
                    "cached": False,
                    "sources_used": 0,
                    "errors": source_errors or None,
                    "sources": source_metrics,
                    "duration_ms": int((time.perf_counter() - start) * 1000),
                },
            )
            yield _sse_event(
                "complete",
                {
                    "session_id": session_id,
                    "sources_used": 0,
                    "citations": [],
                    "errors": source_errors or None,
                },
            )
            return

        # --- Step 3-4: Ingest + store (done locally or via Celery chord callback) ---
        if chunks is None:
            yield _sse_event(
                "status",
                {
                    "phase": "processing",
                    "results_count": sources_used or len(flat_results),
                },
            )
            chunks = await self._ingestion_pipeline.process(flat_results)

            if not chunks:
                await self._persist_turn(
                    session_id=session_id,
                    user_id=user_id,
                    query=query,
                    answer="",
                    citations=[],
                    metrics={
                        "depth": depth,
                        "cached": False,
                        "sources_used": len(flat_results),
                        "chunks_count": 0,
                        "duration_ms": int((time.perf_counter() - start) * 1000),
                    },
                )
                yield _sse_event(
                    "complete",
                    {
                        "session_id": session_id,
                        "sources_used": len(flat_results),
                        "citations": [],
                    },
                )
                return

            yield _sse_event(
                "status", {"phase": "storing", "chunks_count": len(chunks)}
            )
            collection_name = VectorStore.collection_name_for_session(session_id)
            with span(
                "vector_store.upsert", collection=collection_name, chunks=len(chunks)
            ) as upsert:
                upserted = await asyncio.to_thread(
                    self._vector_store.upsert_chunks,
                    collection_name,
                    chunks,
                )
                upsert.set_attr(upserted=upserted)
            logger.info("Stored %d chunks for session %s", upserted, session_id)
        else:
            yield _sse_event(
                "status",
                {
                    "phase": "processing",
                    "results_count": sources_used or len(flat_results),
                },
            )
            yield _sse_event(
                "status", {"phase": "storing", "chunks_count": len(chunks)}
            )

        # --- Step 5: Retrieve top-K via hybrid retrieval (BM25 + dense) ---
        yield _sse_event("status", {"phase": "retrieving"})
        relevant = await self._retriever.retrieve(
            query=pipeline_query,
            session_id=session_id,
            chunks=chunks,
            top_k=config["retrieval_top_k"],
        )

        # --- Step 6: Stream synthesis via LLM ---
        yield _sse_event("status", {"phase": "synthesizing"})
        full_answer = ""
        with span("synthesize", chunks=len(relevant)) as synth:
            token_events = 0
            async for token in self._synthesizer.synthesize(pipeline_query, relevant):
                full_answer += token
                token_events += 1
                yield _sse_event("token", {"content": token})
            synth.set_attr(answer_chars=len(full_answer), token_events=token_events)

        # --- Step 7: Complete ---
        citations = _build_frontend_citations(relevant)
        set_summary(
            sources_used=sources_used or len(flat_results),
            chunks=len(chunks),
            citations=len(citations),
            answer_chars=len(full_answer),
            source_errors=len(source_errors),
        )
        complete_data: dict[str, Any] = {
            "session_id": session_id,
            "sources_used": sources_used or len(flat_results),
            "citations": citations,
        }
        if source_errors:
            complete_data["errors"] = source_errors
        yield _sse_event("complete", complete_data)
        turn_id = await self._persist_turn(
            session_id=session_id,
            user_id=user_id,
            query=query,
            answer=full_answer,
            citations=citations,
            metrics={
                "depth": depth,
                "cached": False,
                "sources_used": sources_used or len(flat_results),
                "chunks_count": len(chunks),
                "errors": source_errors or None,
                "sources": source_metrics,
                "duration_ms": int((time.perf_counter() - start) * 1000),
                "pipeline_query_augmented": pipeline_query != query,
            },
        )
        self._schedule_knowledge_update(
            turn_id=turn_id,
            user_id=user_id,
            session_id=session_id,
            query=query,
            answer=full_answer,
        )

        # --- Cache store (Tier 1 + Tier 2) ---
        if enable_cache and self._cache is not None:
            with span("cache_store"):
                await self._store_cache(
                    query_hash=query_hash,
                    answer=full_answer,
                    citations=citations,
                    sources_used=sources_used or len(flat_results),
                    source_errors=source_errors,
                    flat_results=flat_results,
                )

    # ------------------------------------------------------------------
    # Deep research: the ReAct agent
    # ------------------------------------------------------------------

    def _agent_reasoner(self) -> Any | None:
        """The agent's reasoning model: the injected one, else an
        ``LLMClient`` when the configured provider has a key (without one
        the agent follows its fixed strategy)."""
        if self._agent_llm is None:
            settings = get_settings()
            provider = (settings.llm_provider or "google").lower()
            key = (
                settings.nvidia_api_key
                if provider == "nvidia"
                else settings.google_api_key
            )
            if key:
                from app.core.llm import LLMClient

                self._agent_llm = LLMClient()
        return self._agent_llm

    def _agent_recall(self, user_id: UUID | None) -> Any | None:
        """Cross-session memory for the recall tool; signed-in runs only."""
        if user_id is None:
            return None
        if self._agent_memory is None and self._db_sessionmaker is not None:
            from app.knowledge.graph import KnowledgeGraph
            from app.knowledge.memory import KnowledgeMemory

            self._agent_memory = KnowledgeMemory(
                self._db_sessionmaker,
                self._vector_store,
                self._embedder,
                KnowledgeGraph(self._db_sessionmaker),
            )
        return self._agent_memory

    @traced("agent_pipeline", inputs=("query",), output=False)
    async def _run_agent_pipeline(
        self,
        *,
        session_id: str,
        query: str,
        pipeline_query: str,
        sources: Optional[list[str]],
        enable_cache: bool,
        user_id: UUID | None,
        start: float,
    ) -> AsyncGenerator[dict[str, str], None]:
        from app.agents.coordinator import ResearchCoordinator
        from app.agents.state import AGENT_EXPANDED_TAG, AgentState
        from app.agents.tools import ResearchEnv

        settings = get_settings()
        config = DEPTH_CONFIG["deep"]
        set_summary(agent=True)
        yield _sse_event("status", {"phase": "planning", "session_id": session_id})

        llm = self._agent_reasoner()
        env = ResearchEnv(
            session_id=session_id,
            source_registry=self._source_registry,
            ingestion=self._ingestion_pipeline,
            vector_store=self._vector_store,
            max_results=config["max_results_per_source"],
            allowed_sources=sources,
            memory=self._agent_recall(user_id),
            user_id=user_id,
            llm=llm,
        )
        allowed = {a.name for a in env.available_adapters()}
        for name, reason in self._unavailable_requested(sources):
            if name not in allowed:
                yield _sse_event("source_error", {"source": name, "error": reason})

        if not allowed:
            set_summary(sources_used=0, no_sources=True)
            await self._persist_turn(
                session_id=session_id,
                user_id=user_id,
                query=query,
                answer="",
                citations=[],
                metrics={
                    "depth": "deep",
                    "cached": False,
                    "agent_mode": True,
                    "sources_used": 0,
                    "errors": ["No available sources"],
                    "duration_ms": int((time.perf_counter() - start) * 1000),
                },
            )
            yield _sse_event(
                "complete",
                {
                    "session_id": session_id,
                    "sources_used": 0,
                    "citations": [],
                    "errors": ["No available sources"],
                },
            )
            return

        state = AgentState(
            session_id=session_id,
            original_query=query,
            context_query=pipeline_query if pipeline_query != query else None,
            user_id=user_id,
            max_iterations=max(1, settings.agent_max_iterations),
        )
        if pipeline_query != query:
            # A follow-up: plan around the earlier questions, and start from
            # what the session's earlier turns already found.
            from app.core.context_manager import ContextManager

            state.focus_query = ContextManager.follow_up_focus(pipeline_query, query)
            prior = await self._prior_passages(session_id, state.topic)
            state.gathered_knowledge = prior
            state.prior_count = len(prior)
            annotate(prior_passages=len(prior))
        coordinator = ResearchCoordinator(
            deps=self.agent_deps(user_id, llm=llm),
            dispatcher=self._specialist_dispatcher(user_id, llm=llm),
            max_iterations=state.max_iterations,
            time_budget_s=settings.agent_time_budget_s or None,
            specialist_timeout_s=settings.agent_specialist_timeout_s,
            multi_agent=settings.agent_multi_enabled,
        )

        full_answer = ""
        async for event in coordinator.run(state, env):
            if event.type == "token":
                full_answer += str(event.data.get("content") or "")
            yield event.to_sse()

        citations = _build_frontend_citations(coordinator.relevant)
        sources_used = coordinator.results_total
        errors = coordinator.errors
        set_summary(
            sources_used=sources_used,
            chunks=len(state.gathered_knowledge),
            citations=len(citations),
            answer_chars=len(full_answer),
            source_errors=len(errors),
            iterations=coordinator.total_steps(),
            confidence=coordinator.confidence,
            agent_mode=coordinator.mode,
        )

        # Saved first, so `complete` can carry the turn's id (for its trace).
        turn_id = await self._persist_turn(
            session_id=session_id,
            user_id=user_id,
            query=query,
            answer=full_answer,
            citations=citations,
            metrics={
                "depth": "deep",
                "cached": False,
                "agent_mode": True,
                "sources_used": sources_used,
                "chunks_count": len(state.gathered_knowledge),
                "errors": errors or None,
                "sources": coordinator.source_stats or None,
                "duration_ms": int((time.perf_counter() - start) * 1000),
                "pipeline_query_augmented": pipeline_query != query,
                "agent": coordinator.audit(),
            },
        )
        if turn_id is not None:
            await self._store_agent_traces(
                session_id, turn_id, coordinator.trace_rows(citations)
            )

        complete_data: dict[str, Any] = {
            "session_id": session_id,
            "turn_id": turn_id,
            "sources_used": sources_used,
            "citations": citations,
            "agent": coordinator.summary(),
        }
        if errors:
            complete_data["errors"] = errors
        yield _sse_event("complete", complete_data)

        if coordinator.expanded_topics:
            await self._tag_session(session_id, AGENT_EXPANDED_TAG)
        self._schedule_knowledge_update(
            turn_id=turn_id,
            user_id=user_id,
            session_id=session_id,
            query=query,
            answer=full_answer,
        )
        if enable_cache and self._cache is not None and full_answer and citations:
            with span("cache_store"):
                await self._store_cache(
                    query_hash=ResearchCache.hash_query(pipeline_query),
                    answer=full_answer,
                    citations=citations,
                    sources_used=sources_used,
                    source_errors=errors,
                    flat_results=[],
                )

    def agent_deps(self, user_id: UUID | None, *, llm: Any = None) -> Any:
        """What research agents need from this pipeline (``AgentDeps``)."""
        from app.agents.specialists import AgentDeps

        config = DEPTH_CONFIG["deep"]
        return AgentDeps(
            source_registry=self._source_registry,
            ingestion=self._ingestion_pipeline,
            vector_store=self._vector_store,
            retriever=self._retriever,
            synthesizer=self._synthesizer,
            query_analyzer=self._query_analyzer,
            llm=llm if llm is not None else self._agent_reasoner(),
            memory=self._agent_recall(user_id),
            max_results=config["max_results_per_source"],
            retrieval_top_k=config["retrieval_top_k"],
        )

    def _specialist_dispatcher(self, user_id: UUID | None, *, llm: Any = None) -> Any:
        """Celery workers when this process queues tasks (the API), else
        in-process (tests, and Celery tasks themselves, which must not wait
        on further tasks)."""
        from app.agents.coordinator import CeleryDispatcher, LocalDispatcher
        from app.agents.events import RedisRelay

        local = LocalDispatcher(self.agent_deps(user_id, llm=llm))
        if self._celery_app is None:
            return local
        return CeleryDispatcher(
            self._celery_app, RedisRelay(get_settings().redis_url), local
        )

    async def _store_agent_traces(
        self, session_id: str, turn_id: str, rows: list[dict[str, Any]]
    ) -> None:
        """Save the run's agent traces (best effort: the answer is saved)."""
        if self._db_sessionmaker is None or not rows:
            return
        from app.agents.trace import store_traces

        try:
            with span("store_agent_traces", agents=len(rows)):
                await store_traces(
                    self._db_sessionmaker,
                    session_id=session_id,
                    turn_id=turn_id,
                    rows=rows,
                )
        except Exception:
            logger.exception("Saving agent traces failed for turn %s", turn_id)

    async def _prior_passages(
        self, session_id: str, query: str, limit: int = 12
    ) -> list[Chunk]:
        """The session's stored passages most about *query* (best effort)."""
        dense = getattr(self._retriever, "dense", None)
        if dense is None:
            return []
        try:
            hits = await dense.retrieve(query=query, session_id=session_id, top_k=limit)
        except Exception:
            logger.exception("Agent: loading the session's passages failed")
            return []
        return [h.chunk for h in hits]

    async def _tag_session(self, session_id: str, tag: str) -> None:
        """Add *tag* to a saved session's tags (best effort)."""
        if self._db_sessionmaker is None:
            return
        try:
            from app.db.models import ResearchSession

            async with self._db_sessionmaker() as db:
                session = await db.get(ResearchSession, UUID(session_id))
                if session is None:
                    return
                tags = list(session.tags or [])
                if tag not in tags:
                    session.tags = [*tags, tag]
                    await db.commit()
        except Exception:
            logger.exception("Failed to tag session %s", session_id)

    async def _store_cache(
        self,
        *,
        query_hash: str,
        answer: str,
        citations: list[dict[str, Any]],
        sources_used: int,
        source_errors: list[str],
        flat_results: list[SourceResult],
    ) -> None:
        if self._cache is not None:
            try:
                await self._cache.set_research(
                    query_hash,
                    {
                        "answer": answer,
                        "citations": citations,
                        "sources_used": sources_used,
                        "errors": source_errors or None,
                    },
                )

                by_source: dict[str, list[dict[str, Any]]] = {}
                for r in flat_results:
                    by_source.setdefault(r.source_name, []).append(r.model_dump())
                for src, data in by_source.items():
                    await self._cache.set_source_results(src, query_hash, data)
            except Exception:
                logger.exception("Failed to write research cache")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolve_adapters(self, sources: Optional[list[str]]) -> list[SourceAdapter]:
        """Map requested source names to available adapters, each one once.

        Falls back to all available adapters when *sources* is ``None`` or
        none of the requested names match a registered, available adapter.
        """
        if sources is None:
            return self._source_registry.get_available()

        adapters: list[SourceAdapter] = []
        for name in dict.fromkeys(sources):
            adapter = self._source_registry.get(name)
            if adapter and adapter.is_available():
                adapters.append(adapter)
            else:
                logger.warning("Requested source '%s' not available; skipping", name)

        return adapters if adapters else self._source_registry.get_available()

    def _unavailable_requested(
        self, sources: Optional[list[str]]
    ) -> list[tuple[str, str]]:
        """Requested source names that cannot be searched, with the reason,
        so the client can mark them failed instead of waiting forever."""
        missing: list[tuple[str, str]] = []
        for name in dict.fromkeys(sources or []):
            adapter = self._source_registry.get(name)
            if adapter is None:
                missing.append((name, "unknown source"))
            elif not adapter.is_available():
                missing.append((name, adapter.unavailable_reason() or "not available"))
        return missing

    @traced("source_fanout", inputs=("sub_queries", "max_results"), output=False)
    async def _fan_out_searches(
        self,
        adapters: list[SourceAdapter],
        sub_queries: list[str],
        max_results: int,
        *,
        session_id: str,
    ) -> FanOut:
        """Search all sources concurrently, locally or via a Celery chord
        (which also ingests and stores the chunks)."""
        annotate(
            sources=[a.name for a in adapters],
            mode="celery" if self._celery_app is not None else "local",
        )
        if self._celery_app is not None:
            return await self._fan_out_searches_celery(
                adapters=adapters,
                sub_queries=sub_queries,
                max_results=max_results,
                session_id=session_id,
            )

        tasks = [
            self._safe_search(adapter, sub_query, max_results)
            for adapter in adapters
            for sub_query in sub_queries
        ]
        search_outcomes = await asyncio.gather(*tasks)

        fan = FanOut(
            source_stats={
                a.name: {"results": 0, "latency_ms": 0, "error": None} for a in adapters
            }
        )
        for outcome in search_outcomes:
            _merge_outcome(fan, outcome)
        fan.sources_used = len(fan.results)
        annotate(results=len(fan.results), errors=len(fan.errors))
        return fan

    @traced("celery_chord", inputs=(), output=False)
    async def _fan_out_searches_celery(
        self,
        *,
        adapters: list[SourceAdapter],
        sub_queries: list[str],
        max_results: int,
        session_id: str,
    ) -> FanOut:
        """Dispatch source fan-out via Celery chord(group(...))(callback)."""
        from celery import chord

        # Use task names to avoid importing worker modules in the web process.
        header = [
            self._celery_app.signature(
                "workers.tasks.search_source",
                kwargs={
                    "source_name": a.name,
                    "sub_queries": sub_queries,
                    "max_results": max_results,
                },
                queue="search",
            )
            for a in adapters
        ]
        callback = self._celery_app.signature(
            "workers.callbacks.process_results",
            kwargs={"session_id": session_id},
            queue="ingestion",
        )

        async_result = chord(header)(callback)
        annotate(header_tasks=len(header), chord_id=getattr(async_result, "id", None))

        try:
            # Worst-case includes header tasks + callback; keep a generous bound.
            payload: dict[str, Any] = await _wait_for_result(async_result, timeout=90)
        except Exception as exc:
            # The callback (ingestion) failed or timed out. The search tasks
            # usually finished: use their results and ingest in-process.
            outcomes = await asyncio.to_thread(_header_outcomes, async_result)
            if not outcomes:
                raise
            logger.warning(
                "Celery chord failed (%s: %s); ingesting %d source outcomes in-process",
                type(exc).__name__,
                exc,
                len(outcomes),
            )
            annotate(chord_failed=type(exc).__name__)
            return _fan_out_from_outcomes(adapters, outcomes)

        errors: list[str] = list(payload.get("errors") or [])
        stats: dict[str, dict[str, Any]] = dict(payload.get("source_stats") or {})
        if not stats:
            # Older callback payloads only carried counts.
            stats = {
                name: {"results": int(count), "latency_ms": 0, "error": None}
                for name, count in (payload.get("source_counts") or {}).items()
            }
        sources_used = int(payload.get("sources_used") or 0)
        chunks: list[Chunk] = []
        for raw in payload.get("chunks") or []:
            try:
                chunks.append(Chunk(**raw))
            except Exception as exc:
                errors.append(f"ingestion: invalid_chunk_payload ({exc})")

        annotate(sources_used=sources_used, chunks=len(chunks), errors=len(errors))
        return FanOut(
            results=[],
            errors=errors,
            chunks=chunks,
            source_stats=stats,
            sources_used=sources_used,
        )

    # One source search that never raises (shared with the agent tools).
    _safe_search = staticmethod(safe_search)


async def _wait_for_result(
    result: Any, *, timeout: float, interval: float = 0.2
) -> Any:
    """A Celery task's return value, once it is ready (raises what it raised).

    Asks every *interval* seconds instead of blocking in ``result.get()``: that
    would hold a thread for the whole wait, and the pool has only a few on a
    small server (6 on two cores).
    """
    deadline = time.monotonic() + timeout
    while not await asyncio.to_thread(result.ready):
        if time.monotonic() >= deadline:
            raise TimeoutError(f"no result within {timeout:g} s")
        await asyncio.sleep(interval)
    return await asyncio.to_thread(result.get, timeout=10)


def _header_outcomes(async_result: Any) -> list[dict[str, Any]] | None:
    """The search tasks' return values from a chord whose callback failed."""
    parent = getattr(async_result, "parent", None)
    if parent is None:
        return None
    try:
        raw = parent.get(timeout=10, propagate=False)
    except Exception:
        logger.exception("Could not read the chord's search results")
        return None
    return [o for o in raw or [] if isinstance(o, dict) and "source" in o]


def _fan_out_from_outcomes(
    adapters: list[SourceAdapter], outcomes: list[dict[str, Any]]
) -> FanOut:
    """Rebuild a local fan-out (chunks=None: ingest in-process) from the
    JSON outcomes of ``workers.tasks.search_source``."""
    fan = FanOut(
        source_stats={
            a.name: {"results": 0, "latency_ms": 0, "error": None} for a in adapters
        }
    )
    for out in outcomes:
        results: list[SourceResult] = []
        for raw in out.get("results") or []:
            try:
                results.append(SourceResult(**raw))
            except Exception:
                continue
        _merge_outcome(
            fan,
            {
                "source": out["source"],
                "results": results,
                "error": out.get("error"),
                "latency_ms": out.get("latency_ms") or 0,
            },
        )
    fan.sources_used = len(fan.results)
    return fan


def _merge_outcome(fan: FanOut, outcome: dict[str, Any]) -> None:
    """Fold one ``_safe_search`` outcome into the fan-out totals.  Sub-queries
    of a source run concurrently, so its latency is the slowest one."""
    name = outcome["source"]
    st = fan.source_stats.setdefault(
        name, {"results": 0, "latency_ms": 0, "error": None}
    )
    fan.results.extend(outcome["results"])
    st["results"] += len(outcome["results"])
    st["latency_ms"] = max(st["latency_ms"], int(outcome.get("latency_ms") or 0))
    if outcome["error"]:
        st["error"] = st["error"] or outcome["error"]
        message = f"{name}: {outcome['error']}"
        if message not in fan.errors:
            fan.errors.append(message)


def _aggregate_source_counts(results: list[SourceResult]) -> list[tuple[str, int]]:
    """Aggregate result counts by source name for ``source_complete`` events."""
    counts: dict[str, int] = {}
    for r in results:
        counts[r.source_name] = counts.get(r.source_name, 0) + 1
    return list(counts.items())
