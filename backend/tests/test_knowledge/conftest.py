from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.models import Base, ResearchSession, User
from app.db.session import create_sessionmaker
from app.knowledge.graph import KnowledgeGraph


@pytest_asyncio.fixture
async def kg(tmp_path):
    """A KnowledgeGraph on a temp SQLite DB with two users and three sessions.

    user_a owns s1 and s2; user_b owns s3.
    """
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'kg.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)

    env = SimpleNamespace(
        sm=sm,
        graph=KnowledgeGraph(sm),
        user_a=uuid4(),
        user_b=uuid4(),
        s1=uuid4(),
        s2=uuid4(),
        s3=uuid4(),
    )
    async with sm() as db:
        db.add_all(
            [
                User(id=env.user_a, external_id="user-a"),
                User(id=env.user_b, external_id="user-b"),
            ]
        )
        await db.flush()
        db.add_all(
            [
                ResearchSession(id=env.s1, user_id=env.user_a),
                ResearchSession(id=env.s2, user_id=env.user_a),
                ResearchSession(id=env.s3, user_id=env.user_b),
            ]
        )
        await db.commit()

    yield env
    await engine.dispose()
