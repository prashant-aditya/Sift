import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes.analytics import router as analytics_router
from app.api.routes.export import router as export_router
from app.api.routes.health import router as health_router
from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.notifications import router as notifications_router
from app.api.routes.research import router as research_router
from app.api.routes.schedules import router as schedules_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.sharing import router as sharing_router
from app.api.routes.sources import router as sources_router
from app.api.routes.suggestions import router as suggestions_router
from app.api.routes.traces import router as traces_router
from app.cache.embedding_cache import EmbeddingCache
from app.cache.redis_cache import ResearchCache
from app.config import get_settings
from app.core.logging_config import setup_logging
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from app.db.session import create_engine, create_sessionmaker
from app.db.vector_store import VectorStore
from app.ingestion.embedder import EmbeddingGenerator
from app.ingestion.pipeline import IngestionPipeline
from app.knowledge.entities import EntityExtractor
from app.knowledge.graph import KnowledgeGraph
from app.knowledge.updater import KnowledgeUpdater
from app.middleware.request_context import RequestContextMiddleware
from app.observability import install as install_observability
from app.observability.fastapi_hooks import (
    CorrelationIdMiddleware,
    TraceRootMiddleware,
    drain_pending,
)
from app.sources.plugin_loader import build_source_registry
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Built-in adapters plus plugins/ (broken plugins are skipped with a
    # warning).
    source_registry = build_source_registry()

    embedding_cache = EmbeddingCache(max_entries=10_000)
    embedder = EmbeddingGenerator(
        hf_api_token=settings.hf_api_token,
        model_name=settings.embedding_model,
        embedding_cache=embedding_cache,
    )

    app.state.source_registry = source_registry
    app.state.query_analyzer = QueryAnalyzer()
    app.state.vector_store = VectorStore()
    app.state.embedder = embedder
    app.state.ingestion_pipeline = IngestionPipeline(embedder=embedder)
    app.state.synthesizer = Synthesizer()
    app.state.celery_app = celery_app
    app.state.research_cache = ResearchCache.from_url(settings.redis_url)

    db_engine = create_engine(settings)
    app.state.db_engine = db_engine
    app.state.db_sessionmaker = create_sessionmaker(db_engine)
    app.state.knowledge_updater = KnowledgeUpdater(
        EntityExtractor(), KnowledgeGraph(app.state.db_sessionmaker)
    )

    logger.info(
        "Starting Sift backend — chroma_dir=%s, llm=%s, sources=%s",
        settings.chroma_persist_dir,
        settings.llm_model,
        [s.name for s in source_registry.get_available()],
    )
    yield
    try:
        await drain_pending()
    except Exception:
        logger.exception("Failed to finish saving traces")
    try:
        await db_engine.dispose()
    except Exception:
        logger.exception("Failed to dispose DB engine")
    logger.info("Shutting down Sift backend")


def create_app() -> FastAPI:
    setup_logging()
    install_observability()

    app = FastAPI(
        title="Sift Research Engine",
        description="AI-powered multi-source research engine",
        version="0.1.0",
        lifespan=lifespan,
    )

    # Last added runs first: CORS -> call ids -> trace root -> request context.
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(TraceRootMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Trace-Id", "X-Correlation-ID", "X-LLM-Usage"],
    )

    app.include_router(health_router)
    app.include_router(analytics_router)
    app.include_router(export_router)
    app.include_router(knowledge_router)
    app.include_router(notifications_router)
    app.include_router(research_router)
    app.include_router(schedules_router)
    app.include_router(sessions_router)
    app.include_router(sharing_router)
    app.include_router(sources_router)
    app.include_router(suggestions_router)
    app.include_router(traces_router)

    return app


app = create_app()
