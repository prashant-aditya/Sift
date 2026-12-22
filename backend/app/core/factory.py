"""Building the research pipeline outside FastAPI (Celery tasks).

The API builds its services once at startup (``app.main.lifespan``). Background
tasks that run whole research questions, such as scheduled briefings, build
the same pipeline here.
"""

from __future__ import annotations

from typing import Any

from app.cache.embedding_cache import EmbeddingCache
from app.config import get_settings
from app.core.orchestrator import ResearchOrchestrator
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from app.db.vector_store import VectorStore
from app.ingestion.embedder import EmbeddingGenerator
from app.ingestion.pipeline import IngestionPipeline
from app.knowledge.entities import EntityExtractor
from app.knowledge.graph import KnowledgeGraph
from app.knowledge.updater import KnowledgeUpdater
from app.sources.plugin_loader import build_source_registry


def build_embedder() -> EmbeddingGenerator:
    settings = get_settings()
    return EmbeddingGenerator(
        hf_api_token=settings.hf_api_token,
        model_name=settings.embedding_model,
        embedding_cache=EmbeddingCache(max_entries=10_000),
    )


def build_orchestrator(
    *, db_sessionmaker: Any, embedder: EmbeddingGenerator | None = None
) -> ResearchOrchestrator:
    """A research orchestrator that runs every step in this process.

    No Celery: a task waiting on its own sub-tasks can deadlock a small
    worker pool, so sources are searched in-process. No answer cache: a
    scheduled briefing should find what's new, not repeat yesterday's answer.
    Knowledge extraction runs in-process too; call
    ``drain_background_tasks()`` before the event loop closes.

    Pass *embedder* to reuse one across tasks (its model loads once).
    """
    embedder = embedder or build_embedder()
    return ResearchOrchestrator(
        query_analyzer=QueryAnalyzer(),
        source_registry=build_source_registry(),
        ingestion_pipeline=IngestionPipeline(embedder=embedder),
        vector_store=VectorStore(),
        embedder=embedder,
        synthesizer=Synthesizer(),
        celery_app=None,
        cache=None,
        db_sessionmaker=db_sessionmaker,
        knowledge_updater=KnowledgeUpdater(
            EntityExtractor(), KnowledgeGraph(db_sessionmaker)
        ),
    )
