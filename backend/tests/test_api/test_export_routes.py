"""CP-3.6.4: export endpoints."""

from __future__ import annotations

import io
import json
import re
import zipfile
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

from app.api.routes.export import router as export_router
from app.db.models import Base, ResearchSession, ResearchTurn, User
from app.db.session import create_sessionmaker
from app.knowledge.entities import Entity, Relationship
from app.knowledge.export import VAULT_ROOT
from app.knowledge.graph import KnowledgeGraph

SECRET = "test-secret"
NOW = datetime.now(timezone.utc)
WIKILINK = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")


def _headers(sub: str) -> dict[str, str]:
    token = jwt.encode(
        {"sub": sub, "exp": NOW + timedelta(hours=1)}, SECRET, algorithm="HS256"
    )
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture
async def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'e.db'}",
        pool_size=1,
        max_overflow=0,
        pool_timeout=3,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)

    app = FastAPI()
    app.include_router(export_router)
    app.state.db_sessionmaker = sm
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    async def user_id(sub: str) -> UUID:
        await client.get("/api/v1/knowledge/export?format=json", headers=_headers(sub))
        async with sm() as db:
            return (
                await db.execute(select(User.id).where(User.external_id == sub))
            ).scalar_one()

    async def new_session(
        owner: UUID, name: str = "Kafka vs RabbitMQ", status: str = "active"
    ) -> UUID:
        sid = uuid4()
        async with sm() as db:
            db.add(ResearchSession(id=sid, user_id=owner, name=name, status=status))
            for i, query in enumerate(["kafka vs rabbitmq", "kafka ordering"]):
                db.add(
                    ResearchTurn(
                        id=uuid4(),
                        session_id=sid,
                        query=query,
                        answer=f"Answer {i} [1].",
                        citations=[
                            {
                                "id": 1,
                                "title": "Kafka docs",
                                "url": "https://kafka.apache.org/",
                                "source_name": "duckduckgo",
                                "relevance_score": 0.9,
                            }
                        ],
                        metrics={"sources_used": 1},
                        created_at=NOW + timedelta(seconds=i),
                        updated_at=NOW + timedelta(seconds=i),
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
            ],
        )
        await graph.add_relationships(
            user_id=owner,
            session_id=session,
            relationships=[
                Relationship(source="kafka", target="rabbitmq", type="compared_with")
            ],
            resolved=resolved,
        )

    yield SimpleNamespace(
        client=client, user_id=user_id, new_session=new_session, seed=seed
    )
    await client.aclose()
    await engine.dispose()


@pytest.mark.parametrize(
    "path",
    [
        f"/api/v1/sessions/{uuid4()}/export?format=markdown",
        "/api/v1/knowledge/export?format=obsidian",
    ],
)
async def test_exports_require_auth(env, path):
    assert (await env.client.get(path)).status_code == 401


async def test_session_markdown_download(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    await env.seed(alice, sid)

    resp = await env.client.get(
        f"/api/v1/sessions/{sid}/export?format=markdown", headers=_headers("alice")
    )

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/markdown")
    assert resp.headers["content-disposition"] == (
        'attachment; filename="Kafka vs RabbitMQ.md"; '
        "filename*=UTF-8''Kafka%20vs%20RabbitMQ.md"
    )
    md = resp.text
    assert md.startswith("# Kafka vs RabbitMQ")
    assert md.index("## 1. kafka vs rabbitmq") < md.index("## 2. kafka ordering")
    assert "1. [Kafka docs](<https://kafka.apache.org/>) — duckduckgo" in md
    assert "**Key entities:** kafka, rabbitmq" in md


async def test_session_markdown_is_the_default_format(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    resp = await env.client.get(
        f"/api/v1/sessions/{sid}/export", headers=_headers("alice")
    )
    assert resp.status_code == 200
    assert resp.text.startswith("# Kafka vs RabbitMQ")


async def test_session_json_download(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice, name="Café notes")
    await env.seed(alice, sid)

    resp = await env.client.get(
        f"/api/v1/sessions/{sid}/export?format=json", headers=_headers("alice")
    )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/json"
    assert (
        "filename*=UTF-8''Caf%C3%A9%20notes.json"
        in (resp.headers["content-disposition"])
    )
    data = json.loads(resp.content)
    assert data["session"]["id"] == str(sid)
    assert len(data["turns"]) == 2
    assert data["turns"][0]["citations"][0]["title"] == "Kafka docs"
    assert {e["name"] for e in data["knowledge"]["entities"]} == {"kafka", "rabbitmq"}
    assert data["knowledge"]["relationships"][0]["type"] == "compared_with"


async def test_unknown_format_is_rejected(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    resp = await env.client.get(
        f"/api/v1/sessions/{sid}/export?format=pdf", headers=_headers("alice")
    )
    assert resp.status_code == 422


async def test_other_users_session_is_not_found(env):
    alice = await env.user_id("alice")
    await env.user_id("bob")
    sid = await env.new_session(alice)

    for fmt in ("markdown", "json"):
        resp = await env.client.get(
            f"/api/v1/sessions/{sid}/export?format={fmt}", headers=_headers("bob")
        )
        assert resp.status_code == 404
    missing = await env.client.get(
        f"/api/v1/sessions/{uuid4()}/export", headers=_headers("alice")
    )
    assert missing.status_code == 404


async def test_knowledge_obsidian_vault(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    await env.seed(alice, sid)
    await env.new_session(alice, name="Old archived work", status="archived")
    bob = await env.user_id("bob")
    await env.new_session(bob, name="Bob private research")

    resp = await env.client.get(
        "/api/v1/knowledge/export?format=obsidian", headers=_headers("alice")
    )

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"
    assert re.search(
        r'filename="sift-obsidian-vault-\d{4}-\d{2}-\d{2}\.zip"',
        resp.headers["content-disposition"],
    )
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        files = {n: zf.read(n).decode("utf-8") for n in zf.namelist()}

    assert set(files) == {
        f"{VAULT_ROOT}/Sift Knowledge.md",
        f"{VAULT_ROOT}/Entities/kafka.md",
        f"{VAULT_ROOT}/Entities/rabbitmq.md",
        f"{VAULT_ROOT}/Sessions/Kafka vs RabbitMQ.md",
    }
    for name, text in files.items():
        for target in WIKILINK.findall(text):
            assert f"{VAULT_ROOT}/{target}.md" in files, (name, target)
    assert "[[Entities/rabbitmq|rabbitmq]]" in files[f"{VAULT_ROOT}/Entities/kafka.md"]


async def test_knowledge_json_and_default_format(env):
    alice = await env.user_id("alice")
    sid = await env.new_session(alice)
    await env.seed(alice, sid)

    resp = await env.client.get(
        "/api/v1/knowledge/export?format=json", headers=_headers("alice")
    )
    data = json.loads(resp.content)
    assert data["format"] == "sift.knowledge.v1"
    assert len(data["entities"]) == 2
    assert [s["name"] for s in data["sessions"]] == ["Kafka vs RabbitMQ"]

    default = await env.client.get(
        "/api/v1/knowledge/export", headers=_headers("alice")
    )
    assert default.headers["content-type"] == "application/zip"


async def test_knowledge_export_for_a_new_user_is_empty(env):
    resp = await env.client.get(
        "/api/v1/knowledge/export?format=obsidian", headers=_headers("newcomer")
    )
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        assert zf.namelist() == [f"{VAULT_ROOT}/Sift Knowledge.md"]
