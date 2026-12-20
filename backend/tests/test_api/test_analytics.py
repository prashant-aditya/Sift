"""Analytics endpoint (CP-3.8.1, CP-3.8.2)."""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select

from app.api.routes import analytics as analytics_module
from app.api.routes.analytics import iso_week, router as analytics_router, week_starts
from app.db.models import (
    KnowledgeEntity,
    KnowledgeRelationship,
    ResearchSession,
    ResearchTurn,
    User,
)
from tests.test_api.conftest import auth, client_for

UTC = timezone.utc


@pytest.fixture()
async def app(make_app, monkeypatch):
    async def _states(names: list[str]) -> dict[str, str]:
        return {n: ("open" if n == "reddit" else "closed") for n in names}

    monkeypatch.setattr(analytics_module, "breaker_states", _states)
    return await make_app(analytics_router)


async def _user(sm, sub: str) -> uuid.UUID:
    async with sm() as s:
        found = (
            await s.execute(select(User).where(User.external_id == sub))
        ).scalar_one_or_none()
        if found:
            return found.id
        now = datetime.now(UTC)
        user = User(id=uuid.uuid4(), external_id=sub, created_at=now, updated_at=now)
        s.add(user)
        await s.commit()
        return user.id


async def _session(sm, user_id, *, created: datetime, turns: list[dict[str, Any]]):
    sid = uuid.uuid4()
    async with sm() as s:
        s.add(
            ResearchSession(
                id=sid,
                user_id=user_id,
                name="s",
                status="active",
                created_at=created,
                updated_at=created,
            )
        )
        for metrics in turns:
            s.add(
                ResearchTurn(
                    id=uuid.uuid4(),
                    session_id=sid,
                    query="q",
                    answer="a",
                    citations=[],
                    metrics=metrics,
                    created_at=created,
                    updated_at=created,
                )
            )
        await s.commit()
    return sid


async def _entity(
    sm, user_id, name: str, mentions: int, *, seen: datetime, type_="technology"
):
    eid = uuid.uuid4()
    async with sm() as s:
        s.add(
            KnowledgeEntity(
                id=eid,
                user_id=user_id,
                name=name,
                type=type_,
                description="",
                aliases=[],
                mention_count=mentions,
                first_seen=seen,
                last_seen=seen,
                created_at=seen,
                updated_at=seen,
            )
        )
        await s.commit()
    return eid


@pytest.mark.asyncio
async def test_structure_and_values(app, make_app):
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    now = datetime.now(UTC)
    two_weeks_ago = now - timedelta(weeks=2)

    s1 = await _session(
        sm,
        alice,
        created=two_weeks_ago,
        turns=[
            {
                "cached": False,
                "duration_ms": 4000,
                "sources": {
                    "wikipedia": {"results": 3, "latency_ms": 800, "error": None},
                    "reddit": {"results": 0, "latency_ms": 0, "error": "403"},
                },
            },
        ],
    )
    await _session(
        sm,
        alice,
        created=now,
        turns=[
            {
                "cached": False,
                "duration_ms": 6000,
                "sources": {
                    "wikipedia": {"results": 5, "latency_ms": 1200, "error": None}
                },
            },
            {"cached": True, "duration_ms": 100},
        ],
    )
    # Someone else's data never counts.
    bob = await _user(sm, "bob")
    await _session(sm, bob, created=now, turns=[{"cached": True, "duration_ms": 5}])

    kafka = await _entity(sm, alice, "kafka", 5, seen=two_weeks_ago)
    rabbit = await _entity(sm, alice, "rabbitmq", 2, seen=now, type_="technology")
    await _entity(sm, alice, "raft", 3, seen=now, type_="algorithm")
    async with sm() as s:
        s.add(
            KnowledgeRelationship(
                id=uuid.uuid4(),
                user_id=alice,
                source_entity_id=kafka,
                target_entity_id=rabbit,
                type="alternative_to",
                context="",
                session_id=s1,
                confidence=1.0,
                created_at=now,
                updated_at=now,
            )
        )
        await s.commit()

    async with client_for(app) as c:
        res = await c.get("/api/v1/analytics", headers=auth("alice"))
    assert res.status_code == 200
    data = res.json()

    assert data["total_sessions"] == 2
    assert data["total_queries"] == 3
    assert data["total_entities"] == 3
    assert data["knowledge_graph_stats"] == {"nodes": 3, "edges": 1}

    assert data["cache_stats"] == {
        "hit_rate": pytest.approx(1 / 3, abs=1e-4),
        "avg_hit_latency_ms": 100,
        "avg_miss_latency_ms": 5000,
    }

    weeks = data["research_by_week"]
    assert len(weeks) == 12
    assert weeks[-1] == {"week": iso_week(now), "queries": 2}
    assert {"week": iso_week(two_weeks_ago), "queries": 1} in weeks
    assert sum(w["queries"] for w in weeks) == 3

    perf = data["source_performance"]
    assert perf["wikipedia"] == {
        "avg_latency_ms": 1000,
        "success_rate": 1.0,
        "runs": 2,
        "circuit_breaker": "closed",
    }
    assert perf["reddit"]["success_rate"] == 0.0
    assert perf["reddit"]["avg_latency_ms"] == 0
    assert perf["reddit"]["circuit_breaker"] == "open"

    assert data["top_entities"] == [
        {"name": "kafka", "mentions": 5, "type": "technology"},
        {"name": "raft", "mentions": 3, "type": "algorithm"},
        {"name": "rabbitmq", "mentions": 2, "type": "technology"},
    ]

    by_week = data["knowledge_by_week"]
    assert len(by_week) == 12
    assert by_week[-1] == {"week": iso_week(now), "nodes": 3, "edges": 1, "sessions": 2}
    two_weeks = next(w for w in by_week if w["week"] == iso_week(two_weeks_ago))
    assert two_weeks == {
        "week": iso_week(two_weeks_ago),
        "nodes": 1,
        "edges": 0,
        "sessions": 1,
    }
    # Running totals never shrink.
    assert [w["nodes"] for w in by_week] == sorted(w["nodes"] for w in by_week)


@pytest.mark.asyncio
async def test_new_user_gets_zeros_not_errors(app):
    async with client_for(app) as c:
        res = await c.get("/api/v1/analytics", headers=auth("newcomer"))
    assert res.status_code == 200
    data = res.json()
    assert data["total_sessions"] == 0
    assert data["cache_stats"] == {
        "hit_rate": 0.0,
        "avg_hit_latency_ms": 0,
        "avg_miss_latency_ms": 0,
    }
    assert data["source_performance"] == {}
    assert data["top_entities"] == []
    assert all(w["queries"] == 0 for w in data["research_by_week"])


@pytest.mark.asyncio
async def test_needs_sign_in(app):
    async with client_for(app) as c:
        assert (await c.get("/api/v1/analytics")).status_code == 401


@pytest.mark.slow
@pytest.mark.asyncio
async def test_responds_within_two_seconds_on_a_busy_account(app, make_app):
    """Checkpoint review: "returns meaningful data within <2s"."""
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    now = datetime.now(UTC)
    metrics = {
        "cached": False,
        "duration_ms": 5000,
        "sources": {
            name: {"results": 5, "latency_ms": 900, "error": None}
            for name in (
                "duckduckgo",
                "wikipedia",
                "hackernews",
                "arxiv",
                "stackoverflow",
            )
        },
    }
    async with sm() as s:
        for i in range(300):
            sid = uuid.uuid4()
            created = now - timedelta(hours=i * 6)
            s.add(
                ResearchSession(
                    id=sid,
                    user_id=alice,
                    name=f"s{i}",
                    status="active",
                    created_at=created,
                    updated_at=created,
                )
            )
            for _ in range(5):
                s.add(
                    ResearchTurn(
                        id=uuid.uuid4(),
                        session_id=sid,
                        query="q",
                        answer="a",
                        citations=[],
                        metrics=metrics,
                        created_at=created,
                        updated_at=created,
                    )
                )
        for i in range(1000):
            seen = now - timedelta(hours=i)
            s.add(
                KnowledgeEntity(
                    id=uuid.uuid4(),
                    user_id=alice,
                    name=f"e{i}",
                    type="concept",
                    description="",
                    aliases=[],
                    mention_count=i % 17,
                    first_seen=seen,
                    last_seen=seen,
                    created_at=seen,
                    updated_at=seen,
                )
            )
        await s.commit()

    async with client_for(app) as c:
        started = time.perf_counter()
        res = await c.get("/api/v1/analytics", headers=auth("alice"))
        elapsed = time.perf_counter() - started
    assert res.status_code == 200
    assert res.json()["total_queries"] == 1500
    print(f"analytics on 1500 turns / 1000 entities: {elapsed * 1000:.0f} ms")
    assert elapsed < 2.0


def test_week_starts_are_mondays_oldest_first():
    starts = week_starts(datetime(2026, 12, 20, 15, 0, tzinfo=UTC))  # a Sunday
    assert len(starts) == 12
    assert all(s.weekday() == 0 and s.hour == 0 for s in starts)
    assert starts[-1] == datetime(2026, 12, 14, tzinfo=UTC)
    assert starts == sorted(starts)


@pytest.mark.asyncio
async def test_breaker_states_fail_open_without_redis(monkeypatch):
    monkeypatch.setenv("UPSTASH_REDIS_URL", "redis://127.0.0.1:1/0")
    started = time.perf_counter()
    assert await analytics_module.breaker_states(["wikipedia"]) == {}
    assert time.perf_counter() - started < 2.5
