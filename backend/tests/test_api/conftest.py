"""Shared helpers for the Sprint 10 API tests: an app on a temporary SQLite
database with fake research services, and signed tokens for test users."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
import pytest
import pytest_asyncio
from fastapi import APIRouter, FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

import app.db.session as db_session
from app.core.context_manager import ContextManager
from app.db.models import Base
from app.db.session import create_engine, create_sessionmaker
from app.db.vector_store import RetrievedChunk
from app.ingestion.chunker import Chunk
from app.sources.base import SourceAdapter, SourceResult
from app.sources.registry import SourceRegistry

JWT_SECRET = "test-secret"

ONE_CONNECTION: dict[str, Any] = {
    "pool_size": 1,
    "max_overflow": 0,
    "pool_timeout": 3,
}


@pytest.fixture(autouse=True)
def _one_database_connection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every API test a pool of one connection.

    A route that holds a connection while it opens a second one works for one
    visitor, but a burst of them uses up the pool and then every request waits
    for the others until it times out. With one connection, such a route fails
    its own test instead.
    """

    def create(url: str, **kwargs: Any) -> Any:
        if ":memory:" not in url:
            kwargs.update(ONE_CONNECTION)
        return create_async_engine(url, **kwargs)

    monkeypatch.setattr(db_session, "create_async_engine", create)


def auth(sub: str = "owner", email: str | None = None) -> dict[str, str]:
    claims: dict[str, Any] = {
        "sub": sub,
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    if email:
        claims["email"] = email
    token = jwt.encode(claims, JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


class FakeAdapter(SourceAdapter):
    name = "fake"
    display_name = "Fake Source"

    async def search(self, query, max_results=None):
        return [
            SourceResult(
                title="Fake Result",
                url="https://example.com/fake",
                snippet="A fake search result.",
                source_name=self.name,
            )
        ]

    def is_available(self):
        return True


def _chunk() -> Chunk:
    return Chunk(
        chunk_id="c1",
        text="Ingested content.",
        source_url="https://example.com/fake",
        source_name="fake",
        source_title="Fake Result",
        chunk_index=0,
        total_chunks=1,
        fetched_at=datetime.now(timezone.utc),
        embedding=[0.1] * 384,
    )


def install_fake_pipeline(app: FastAPI) -> None:
    """Research services that answer instantly without network or models."""

    class _QA:
        async def decompose(self, query: str) -> list[str]:
            return [query]

    class _Pipeline:
        async def process(self, _results):
            return [_chunk()]

    class _VS:
        def upsert_chunks(self, *_a, **_kw):
            return 1

        def query_session(self, *_a, **_kw):
            return [RetrievedChunk(chunk=_chunk(), score=0.9, citation_id="fake:c1")]

    class _Embedder:
        async def embed(self, *_a, **_kw):
            return [[0.1] * 384]

    class _Synth:
        async def synthesize(self, *_a, **_kw):
            for token in ["An ", "answer ", "[1]."]:
                yield token

    async def _fake_summary(_text: str) -> str:
        return "SUMMARY"

    registry = SourceRegistry()
    registry.register(FakeAdapter())
    app.state.context_manager = ContextManager(
        summarizer=_fake_summary, max_context_tokens=10_000
    )
    app.state.query_analyzer = _QA()
    app.state.source_registry = registry
    app.state.ingestion_pipeline = _Pipeline()
    app.state.vector_store = _VS()
    app.state.embedder = _Embedder()
    app.state.synthesizer = _Synth()


class AppFactory:
    """Builds an app with the given routers on a fresh database."""

    def __init__(self, tmp_path: Any) -> None:
        self._tmp_path = tmp_path
        self.engine: AsyncEngine | None = None
        self.sessionmaker: async_sessionmaker[AsyncSession] | None = None

    async def __call__(self, *routers: APIRouter, pipeline: bool = False) -> FastAPI:
        class _S:
            database_url = f"sqlite+aiosqlite:///{self._tmp_path / 'm4.db'}"

        self.engine = create_engine(_S())  # type: ignore[arg-type]
        self.sessionmaker = create_sessionmaker(self.engine)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        app = FastAPI()
        for router in routers:
            app.include_router(router)
        app.state.db_engine = self.engine
        app.state.db_sessionmaker = self.sessionmaker
        if pipeline:
            install_fake_pipeline(app)
        return app


@pytest_asyncio.fixture()
async def make_app(tmp_path, monkeypatch) -> AsyncIterator[AppFactory]:
    monkeypatch.setenv("SUPABASE_JWT_SECRET", JWT_SECRET)
    factory = AppFactory(tmp_path)
    yield factory
    if factory.engine is not None:
        await factory.engine.dispose()


def client_for(app: FastAPI) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


ClientFactory = Callable[[FastAPI], AsyncClient]
