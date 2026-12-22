"""Celery tasks for source search fan-out."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.cache.redis_cache import ResearchCache
from app.config import get_settings
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from app.db.vector_store import VectorStore
from app.ingestion.embedder import EmbeddingGenerator
from app.ingestion.pipeline import IngestionPipeline
from app.observability import annotate, set_summary, span
from app.resilience.circuit_breaker import CircuitBreaker, CircuitOpenError
from app.resilience.rate_limiter import TokenBucketRateLimiter
from app.resilience.retry import RetryError, with_retry
from app.retrieval.dense import DenseRetriever
from app.retrieval.hybrid_retriever import HybridRetriever
from app.sources.base import SourceAdapter, SourceError, SourceResult
from app.sources.plugin_loader import build_source_registry, source_rate_limits
from app.sources.registry import SourceRegistry
from redis.asyncio import Redis
from workers.celery_app import celery_app
from celery.exceptions import Retry, SoftTimeLimitExceeded

logger = logging.getLogger(__name__)


def _build_source_registry() -> SourceRegistry:
    # Same sources as the API: built-ins plus plugins/.
    return build_source_registry()


def _run_async(coro):
    # Celery tasks run in a sync context; run async adapter code safely.
    return asyncio.run(coro)


# One task searches every sub-query of a source in turn, so it needs more than
# the global 15 s.  It stays well inside the orchestrator's 90 s chord wait.
@celery_app.task(
    name="workers.tasks.search_source",
    bind=True,
    max_retries=2,
    default_retry_delay=2,
    soft_time_limit=40,
    time_limit=50,
)
def search_source(  # type: ignore[no-untyped-def]
    self,
    *,
    source_name: str,
    sub_queries: list[str],
    max_results: int,
) -> dict[str, Any]:
    """Search a single source adapter with all sub-queries.

    Returns a JSON-serializable dict:
      { "source": str, "results": list[dict], "error": str|None,
        "latency_ms": int }

    A :class:`SourceError` (blocked, rate-limited, timed out) is reported
    as ``error`` and stops the remaining sub-queries; it is not retried.
    Hitting the soft time limit returns the results found so far.
    """
    started = time.perf_counter()
    # Filled as sub-queries finish, so a time-out keeps partial results.
    flat: list[SourceResult] = []
    try:
        settings = get_settings()
        registry = _build_source_registry()
        adapter = registry.get(source_name)
        if adapter is None or not adapter.is_available():
            reason = (
                adapter.unavailable_reason() if adapter is not None else None
            ) or ("unknown source" if adapter is None else "not available")
            return {
                "source": source_name,
                "results": [],
                "error": reason,
                "latency_ms": 0,
            }

        async def _run() -> tuple[list[SourceResult], str | None]:
            redis = None
            circuit_breaker = None
            rate_limiter = None
            try:
                # Create inside the event loop to avoid "no current event loop" issues.
                redis = Redis.from_url(settings.redis_url, decode_responses=True)
                # If Redis isn't reachable (e.g., local unit tests), fail open.
                await redis.ping()
                circuit_breaker = CircuitBreaker(source_name, redis)
                rate_limiter = TokenBucketRateLimiter(
                    redis, limits=source_rate_limits(registry)
                )
            except Exception:
                if redis is not None:
                    try:
                        await redis.aclose()
                    except Exception:
                        pass
                redis = None

            @with_retry(max_retries=2, backoff_base=1.0)
            async def _search_once(q: str) -> list[SourceResult]:
                if circuit_breaker is None or rate_limiter is None:
                    return await adapter.search(q, max_results=max_results)

                async with circuit_breaker:
                    ok = await rate_limiter.acquire(source_name, timeout=10.0)
                    if not ok:
                        raise TimeoutError("rate_limiter_timeout")
                    return await adapter.search(q, max_results=max_results)

            error: str | None = None
            annotate(
                source=source_name,
                resilience="redis" if circuit_breaker is not None else "none",
            )
            for q in sub_queries:
                try:
                    with span(
                        f"search:{source_name}",
                        inputs={"query": q, "max_results": max_results},
                    ) as step:
                        found = await _search_once(q)
                        step.set_attr(results=len(found))
                        step.set_output(titles=[r.title for r in found])
                    flat.extend(found)
                except CircuitOpenError as exc:
                    logger.warning(
                        "circuit open source=%s retry_after=%ss",
                        source_name,
                        exc.retry_after_seconds,
                    )
                    error = "paused after repeated failures"
                    break
                except SourceError as exc:
                    logger.warning("source failed source=%s err=%s", source_name, exc)
                    error = str(exc) or "failed"
                    break
                except RetryError as exc:
                    logger.warning(
                        "retries exhausted source=%s err=%s", source_name, str(exc)
                    )
                    raise
                except Exception:
                    logger.exception("search failed source=%s query=%s", source_name, q)
                    raise
            try:
                if redis is not None:
                    await redis.aclose()
            except Exception:
                pass
            return flat, error

        all_results, error = _run_async(_run())
        set_summary(source=source_name, results=len(all_results), error=error)

        payload = [r.model_dump() for r in all_results]
        return {
            "source": source_name,
            "results": payload,
            "error": error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except SoftTimeLimitExceeded:
        logger.warning(
            "search_source timed out source=%s partial=%d", source_name, len(flat)
        )
        return {
            "source": source_name,
            "results": [r.model_dump() for r in flat],
            "error": "timed out" + (" (partial results)" if flat else ""),
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:
        logger.exception("search_source failed source=%s", source_name)
        try:
            raise self.retry(exc=exc)
        except Retry:
            raise
        except Exception:
            # On final failure Celery raises; return a structured error for safety
            # (not typically reached when retries are exhausted).
            return {
                "source": source_name,
                "results": [],
                "error": str(exc) or type(exc).__name__,
                "latency_ms": int((time.perf_counter() - started) * 1000),
            }


# A refresh is a whole research run (AI, searches, embeddings, AI), about 30-60 s.
# Under the global 15 s limit it never finished.  Nobody is waiting for it.
@celery_app.task(
    name="workers.tasks.refresh_research", soft_time_limit=150, time_limit=170
)
def refresh_research(  # type: ignore[no-untyped-def]
    *,
    query_hash: str,
    query: str,
    sources: list[str] | None = None,
    depth: str = "standard",
) -> dict[str, Any]:
    """Background refresh for stale-while-revalidate.

    Recomputes the research answer and updates Tier-1 cache.  A refresh that
    finds nothing, or writes nothing, leaves the cached answer as it is.
    """
    settings = get_settings()
    cache = ResearchCache.from_url(settings.redis_url)

    registry = _build_source_registry()
    if sources:
        named = (registry.get(s) for s in dict.fromkeys(sources))
        adapters = [a for a in named if a and a.is_available()]
    else:
        adapters = registry.get_available()

    analyzer = QueryAnalyzer()
    embedder = EmbeddingGenerator(
        hf_api_token=settings.hf_api_token,
        model_name=settings.embedding_model,
    )
    ingestion = IngestionPipeline(embedder=embedder)
    store = VectorStore()
    retriever = HybridRetriever(
        dense=DenseRetriever(vector_store=store, embedder=embedder)
    )
    synthesizer = Synthesizer()

    async def _search(
        adapter: SourceAdapter, sub_queries: list[str]
    ) -> list[SourceResult]:
        found: list[SourceResult] = []
        for sq in sub_queries:
            with span(
                f"search:{adapter.name}", inputs={"query": sq, "max_results": 5}
            ) as step:
                try:
                    results = await adapter.search(sq, max_results=5)
                    step.set_attr(results=len(results))
                    found.extend(results)
                except Exception as exc:
                    step.set_error(exc)
                    logger.warning(
                        "refresh_research search failed source=%s err=%s",
                        adapter.name,
                        exc,
                    )
                    # A blocked or rate-limited source fails the next one too.
                    break
        return found

    def _kept(reason: str, sources_used: int) -> dict[str, Any]:
        set_summary(kept_cached_answer=reason)
        return {"ok": False, "reason": reason, "sources_used": sources_used}

    async def _run() -> dict[str, Any]:
        # The same question asked twice while stale queues two refreshes.
        current = await cache.get_research(query_hash)
        if current is not None and current.is_fresh:
            return _kept("already refreshed", 0)

        sub_queries = await analyzer.decompose(query)

        # Sources run side by side; each takes its own sub-queries in turn.
        per_source = await asyncio.gather(*(_search(a, sub_queries) for a in adapters))
        flat = [result for found in per_source for result in found]
        set_summary(sources_used=len(flat), sub_queries=len(sub_queries))
        if not flat:
            return _kept("no sources", 0)

        chunks = await ingestion.process(flat)
        if not chunks:
            return _kept("no readable text", len(flat))

        # Store to a deterministic session collection keyed by query_hash.
        session_id = f"cache_{query_hash[:12]}"
        collection_name = VectorStore.collection_name_for_session(session_id)
        with span("vector_store.upsert", collection=collection_name) as upsert:
            upsert.set_attr(upserted=store.upsert_chunks(collection_name, chunks))

        relevant = await retriever.retrieve(
            query=query, session_id=session_id, chunks=chunks, top_k=15
        )

        answer = ""
        async for tok in synthesizer.synthesize(query, relevant):
            answer += tok
        if not answer.strip():
            return _kept("no answer", len(flat))

        citations = []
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

        await cache.set_research(
            query_hash,
            {
                "answer": answer,
                "citations": citations,
                "sources_used": len(flat),
                "errors": None,
            },
        )
        return {"ok": True, "sources_used": len(flat)}

    return _run_async(_run())


@celery_app.task(
    name="workers.tasks.extract_knowledge",
    bind=True,
    max_retries=2,
    default_retry_delay=5,
    soft_time_limit=60,
    time_limit=90,
)
def extract_knowledge(  # type: ignore[no-untyped-def]
    self,
    *,
    user_id: str,
    session_id: str,
    query: str,
    answer: str,
) -> dict[str, Any]:
    """Extract entities/relationships from one answer into the user's graph.

    LLM or database errors are retried; malformed model output just yields
    an empty update.
    """
    from app.db.session import create_engine, create_sessionmaker
    from app.knowledge.entities import EntityExtractor
    from app.knowledge.graph import KnowledgeGraph
    from app.knowledge.updater import KnowledgeUpdater

    annotate(session_id=session_id)

    async def _run() -> dict[str, Any]:
        engine = create_engine(get_settings())
        try:
            updater = KnowledgeUpdater(
                EntityExtractor(), KnowledgeGraph(create_sessionmaker(engine))
            )
            return await updater.process_turn(
                user_id=user_id, session_id=session_id, query=query, answer=answer
            )
        finally:
            await engine.dispose()

    try:
        return _run_async(_run())
    except Exception as exc:
        logger.exception("extract_knowledge failed session=%s", session_id)
        raise self.retry(exc=exc)
