"""CP-3.3.3 / CP-3.4.x: knowledge and session-graph endpoints."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import jwt
import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.sessions import router as sessions_router
from app.db.models import Base, ResearchSession, ResearchTurn, User
from app.db.session import create_sessionmaker
from app.db.vector_store import VectorStore
from app.ingestion.chunker import Chunk
from app.knowledge.entities import Entity, Relationship
from app.knowledge.graph import KnowledgeGraph

SECRET = "test-secret"
NOW = datetime.now(timezone.utc)


def _headers(sub: str) -> dict[str, str]:
    token = jwt.encode(
        {"sub": sub, "exp": NOW + timedelta(hours=1)}, SECRET, algorithm="HS256"
    )
    return {"Authorization": f"Bearer {token}"}


class _Embedder:
    async def embed(self, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'k.db'}",
        pool_size=1,
        max_overflow=0,
        pool_timeout=3,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)

    app = FastAPI()
    app.include_router(knowledge_router)
    app.include_router(sessions_router)
    app.state.db_sessionmaker = sm
    app.state.vector_store = VectorStore(persist_dir=str(tmp_path / "chroma"))
    app.state.embedder = _Embedder()

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def user_id(sub: str) -> UUID:
        # First authenticated call creates the user row.
        await client.get("/api/v1/knowledge/graph", headers=_headers(sub))
        async with sm() as db:
            return (
                await db.execute(select(User.id).where(User.external_id == sub))
            ).scalar_one()

    async def new_session(owner: UUID, name: str = "Kafka research") -> UUID:
        sid = uuid4()
        async with sm() as db:
            db.add(ResearchSession(id=sid, user_id=owner, name=name))
            db.add(
                ResearchTurn(
                    id=uuid4(),
                    session_id=sid,
                    query="kafka vs rabbitmq",
                    answer="Kafka keeps an ordered log; RabbitMQ routes messages.",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            await db.commit()
        return sid

    graph = KnowledgeGraph(sm)

    async def seed(owner: UUID, session: UUID) -> None:
        resolved = await graph.add_entities(
            user_id=owner,
            session_id=session,
            entities=[
                Entity(name="kafka", type="technology", aliases=["apache kafka"]),
                Entity(name="rabbitmq", type="technology"),
                Entity(name="event streaming", type="concept"),
            ],
        )
        await graph.add_relationships(
            user_id=owner,
            session_id=session,
            relationships=[
                Relationship(source="kafka", target="rabbitmq", type="compared_with"),
                Relationship(
                    source="kafka", target="event streaming", type="implements"
                ),
            ],
            resolved=resolved,
        )

    yield SimpleNamespace(
        app=app,
        client=client,
        sm=sm,
        graph=graph,
        user_id=user_id,
        new_session=new_session,
        seed=seed,
    )
    await client.aclose()
    await engine.dispose()


ENDPOINTS = [
    "/api/v1/knowledge",
    "/api/v1/knowledge/graph",
    "/api/v1/knowledge/search?q=kafka",
    "/api/v1/knowledge/recall?q=kafka",
    "/api/v1/knowledge/entities/kafka",
    "/api/v1/knowledge/connections?from=kafka&to=rabbitmq",
    f"/api/v1/sessions/{uuid4()}/graph",
]


@pytest.mark.parametrize("path", ENDPOINTS)
async def test_every_endpoint_requires_auth(env, path):
    resp = await env.client.get(path)
    assert resp.status_code == 401


async def test_full_graph_returns_nodes_and_edges(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    await env.seed(alice, sid)

    resp = await env.client.get("/api/v1/knowledge/graph", headers=_headers("alice"))

    assert resp.status_code == 200
    body = resp.json()
    assert {n["name"] for n in body["nodes"]} == {
        "kafka",
        "rabbitmq",
        "event streaming",
    }
    node = next(n for n in body["nodes"] if n["name"] == "kafka")
    assert set(node) >= {
        "id",
        "name",
        "type",
        "description",
        "mention_count",
        "first_seen",
        "last_seen",
        "aliases",
        "session_ids",
    }
    assert node["session_ids"] == [str(sid)]
    assert node["aliases"] == ["apache kafka"]
    assert len(body["edges"]) == 2
    edge = body["edges"][0]
    assert set(edge) >= {
        "id",
        "source_id",
        "target_id",
        "type",
        "confidence",
        "context",
    }
    ids = {n["id"] for n in body["nodes"]}
    assert all(e["source_id"] in ids and e["target_id"] in ids for e in body["edges"])


async def test_graph_is_isolated_per_user(env):
    alice = await env.user_id("alice")
    await env.seed(alice, await env.new_session(alice))
    await env.user_id("bob")

    resp = await env.client.get("/api/v1/knowledge/graph", headers=_headers("bob"))
    assert resp.json() == {"nodes": [], "edges": []}
    resp = await env.client.get(
        "/api/v1/knowledge/entities/kafka", headers=_headers("bob")
    )
    assert resp.status_code == 404


async def test_max_nodes_limits_the_graph(env):
    alice = await env.user_id("alice")
    await env.seed(alice, await env.new_session(alice))

    resp = await env.client.get(
        "/api/v1/knowledge/graph?max_nodes=1", headers=_headers("alice")
    )
    assert len(resp.json()["nodes"]) == 1
    assert resp.json()["edges"] == []


async def test_list_knowledge_returns_top_entities(env):
    alice = await env.user_id("alice")
    await env.seed(alice, await env.new_session(alice))

    resp = await env.client.get("/api/v1/knowledge?limit=2", headers=_headers("alice"))
    assert resp.status_code == 200
    assert len(resp.json()["data"]) == 2


async def test_search_returns_scored_entities(env):
    alice = await env.user_id("alice")
    await env.seed(alice, await env.new_session(alice))

    resp = await env.client.get(
        "/api/v1/knowledge/search?q=kafka%20vs%20rabbitmq&limit=10",
        headers=_headers("alice"),
    )

    assert resp.status_code == 200
    names = [m["entity"]["name"] for m in resp.json()]
    assert {"kafka", "rabbitmq"} <= set(names)
    assert all(0 < m["score"] <= 1.5 for m in resp.json())


async def test_search_validates_query(env):
    await env.user_id("alice")
    resp = await env.client.get(
        "/api/v1/knowledge/search?q=", headers=_headers("alice")
    )
    assert resp.status_code == 422


async def test_recall_returns_past_session_chunks(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    env.app.state.vector_store.upsert_session_chunks(
        str(sid),
        [
            Chunk(
                chunk_id="c1",
                text="Kafka partitions scale consumers.",
                source_url="https://kafka.apache.org/",
                source_name="duckduckgo",
                source_title="Apache Kafka",
                chunk_index=0,
                total_chunks=1,
                fetched_at=NOW,
                embedding=[1.0, 0.0, 0.0],
            )
        ],
    )

    on = await env.client.get(
        "/api/v1/knowledge/recall?q=kafka&limit=5", headers=_headers("alice")
    )
    off = await env.client.get(
        "/api/v1/knowledge/recall?q=kafka&recency=off", headers=_headers("alice")
    )

    assert on.status_code == 200 and off.status_code == 200
    [hit] = on.json()
    assert hit["chunk_id"] == "c1"
    assert hit["session_id"] == str(sid)
    assert hit["session_name"] == "Kafka research"
    assert hit["source_title"] == "Apache Kafka"
    assert off.json()[0]["score"] == pytest.approx(hit["similarity"], abs=1e-3)

    bad = await env.client.get(
        "/api/v1/knowledge/recall?q=kafka&recency=maybe", headers=_headers("alice")
    )
    assert bad.status_code == 422


async def test_recall_without_vector_store_is_503(env):
    await env.user_id("alice")
    env.app.state.vector_store = None
    resp = await env.client.get(
        "/api/v1/knowledge/recall?q=x", headers=_headers("alice")
    )
    assert resp.status_code == 503


async def test_entity_detail_includes_neighbourhood_and_timeline(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    await env.seed(alice, sid)

    resp = await env.client.get(
        "/api/v1/knowledge/entities/Apache%20Kafka", headers=_headers("alice")
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["entity"]["name"] == "kafka"
    assert {n["name"] for n in body["graph"]["nodes"]} == {
        "kafka",
        "rabbitmq",
        "event streaming",
    }
    assert len(body["graph"]["edges"]) == 2
    [entry] = body["timeline"]
    assert entry["session_id"] == str(sid)
    assert entry["query"] == "kafka vs rabbitmq"

    missing = await env.client.get(
        "/api/v1/knowledge/entities/nothing", headers=_headers("alice")
    )
    assert missing.status_code == 404


async def test_connections_endpoint(env):
    alice = await env.user_id("alice")
    await env.seed(alice, await env.new_session(alice))

    resp = await env.client.get(
        "/api/v1/knowledge/connections?from=rabbitmq&to=event%20streaming",
        headers=_headers("alice"),
    )
    assert resp.status_code == 200
    [path] = resp.json()["paths"]
    assert [n["name"] for n in path["nodes"]] == [
        "rabbitmq",
        "kafka",
        "event streaming",
    ]
    assert path["length"] == 2

    missing = await env.client.get(
        "/api/v1/knowledge/connections?from=kafka&to=nothing", headers=_headers("alice")
    )
    assert missing.status_code == 404


async def test_session_graph_is_owner_only(env):
    alice = await env.user_id("alice")
    await env.user_id("bob")
    sid = await env.new_session(alice)
    other = await env.new_session(alice, name="Other")
    await env.seed(alice, sid)
    await env.graph.add_entities(
        user_id=alice, session_id=other, entities=[Entity(name="postgresql")]
    )

    mine = await env.client.get(
        f"/api/v1/sessions/{sid}/graph", headers=_headers("alice")
    )
    assert mine.status_code == 200
    names = {n["name"] for n in mine.json()["nodes"]}
    assert names == {"kafka", "rabbitmq", "event streaming"}
    assert len(mine.json()["edges"]) == 2

    theirs = await env.client.get(
        f"/api/v1/sessions/{sid}/graph", headers=_headers("bob")
    )
    assert theirs.status_code == 404
    unknown = await env.client.get(
        f"/api/v1/sessions/{uuid4()}/graph", headers=_headers("alice")
    )
    assert unknown.status_code == 404


async def test_old_knowledge_placeholder_is_gone_from_sessions_router(env):
    paths = {getattr(r, "path", "") for r in env.app.routes}
    assert "/api/v1/knowledge" in paths
    from app.api.routes import sessions

    assert not hasattr(sessions, "list_knowledge")


@pytest.mark.slow
async def test_graph_of_200_entities_responds_under_500ms(env):
    """CP-3.4 checkpoint: graph responses under 500 ms for 200 entities."""
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    names = [f"entity {i}" for i in range(200)]
    resolved = await env.graph.add_entities(
        user_id=alice, session_id=sid, entities=[Entity(name=n) for n in names]
    )
    await env.graph.add_relationships(
        user_id=alice,
        session_id=sid,
        relationships=[
            Relationship(
                source=names[i], target=names[(i * 7 + 3) % 200], type="related_to"
            )
            for i in range(200)
            if i != (i * 7 + 3) % 200
        ],
        resolved=resolved,
    )
    headers = _headers("alice")
    await env.client.get("/api/v1/knowledge/graph", headers=headers)  # warm-up

    for path in ("/api/v1/knowledge/graph", f"/api/v1/sessions/{sid}/graph"):
        started = time.perf_counter()
        resp = await env.client.get(path, headers=headers)
        elapsed = time.perf_counter() - started
        assert resp.status_code == 200
        assert len(resp.json()["nodes"]) == 200
        assert elapsed < 0.5, f"{path} took {elapsed * 1000:.0f} ms"
