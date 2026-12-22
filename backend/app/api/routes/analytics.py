"""Research analytics for the dashboard (CP-3.8.1).

Everything is computed from what the app already records: sessions, the
metrics stored on each research turn (cache hit, duration, per-source latency
and errors), the knowledge graph, and the circuit breakers in Redis. The
response matches the frontend's ``AnalyticsResponse``
(``frontend/src/lib/mock-analytics.ts``).
"""

from __future__ import annotations

import asyncio
import logging
from bisect import bisect_left
from collections.abc import AsyncIterator, Iterable
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_db
from app.config import get_settings
from app.db.models import (
    KnowledgeEntity,
    KnowledgeRelationship,
    ResearchSession,
    ResearchTurn,
    User,
)
from app.observability import traced
from app.resilience.circuit_breaker import CircuitBreaker

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["analytics"])

WEEKS = 12
# Turns read for cache and source statistics (the most recent ones).
MAX_TURNS = 5000
TOP_ENTITIES = 10
_BREAKER_TIMEOUT_S = 0.5

BreakerState = Literal["closed", "half_open", "open"]


class GraphStats(BaseModel):
    nodes: int
    edges: int


class CacheStats(BaseModel):
    hit_rate: float
    avg_hit_latency_ms: int
    avg_miss_latency_ms: int


class WeekCount(BaseModel):
    week: str
    queries: int


class SourcePerformance(BaseModel):
    avg_latency_ms: int
    success_rate: float
    runs: int
    circuit_breaker: Optional[BreakerState] = None


class TopEntity(BaseModel):
    name: str
    mentions: int
    type: str


class KnowledgeWeek(BaseModel):
    week: str
    nodes: int
    edges: int
    sessions: int


class AnalyticsResponse(BaseModel):
    total_sessions: int
    total_queries: int
    total_entities: int
    knowledge_graph_stats: GraphStats
    cache_stats: CacheStats
    research_by_week: list[WeekCount]
    source_performance: dict[str, SourcePerformance]
    top_entities: list[TopEntity]
    knowledge_by_week: list[KnowledgeWeek]


def iso_week(value: datetime) -> str:
    year, week, _ = value.isocalendar()
    return f"{year}-W{week:02d}"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def week_starts(now: datetime, weeks: int = WEEKS) -> list[datetime]:
    """Monday 00:00 UTC of the last ``weeks`` ISO weeks, oldest first."""
    now = _aware(now)
    monday = (now - timedelta(days=now.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return [monday - timedelta(weeks=i) for i in range(weeks - 1, -1, -1)]


def _mean(values: list[int]) -> int:
    return round(sum(values) / len(values)) if values else 0


def _count_before(sorted_times: list[datetime], moment: datetime) -> int:
    return bisect_left(sorted_times, moment)


@traced("analytics.summarize_turns", inputs=(), output=False)
def summarize_turns(
    turns: Iterable[tuple[datetime, dict[str, Any] | None]], starts: list[datetime]
) -> tuple[CacheStats, list[WeekCount], dict[str, dict[str, Any]]]:
    """Cache stats, weekly query counts and raw per-source stats from turns."""
    hits: list[int] = []
    misses: list[int] = []
    per_week = {iso_week(s): 0 for s in starts}
    sources: dict[str, dict[str, Any]] = {}

    for created_at, metrics in turns:
        metrics = metrics or {}
        week = iso_week(_aware(created_at))
        if week in per_week:
            per_week[week] += 1

        duration = int(metrics.get("duration_ms") or 0)
        if metrics.get("cached"):
            hits.append(duration)
        elif duration:
            misses.append(duration)

        for name, stat in (metrics.get("sources") or {}).items():
            if not isinstance(stat, dict):
                continue
            entry = sources.setdefault(name, {"runs": 0, "ok": 0, "latencies": []})
            entry["runs"] += 1
            if not stat.get("error"):
                entry["ok"] += 1
            latency = int(stat.get("latency_ms") or 0)
            if latency > 0:
                entry["latencies"].append(latency)

    total = len(hits) + len(misses)
    cache = CacheStats(
        hit_rate=round(len(hits) / total, 4) if total else 0.0,
        avg_hit_latency_ms=_mean(hits),
        avg_miss_latency_ms=_mean(misses),
    )
    weeks = [WeekCount(week=w, queries=n) for w, n in per_week.items()]
    return cache, weeks, sources


@traced("analytics.circuit_breakers", inputs=("names",))
async def breaker_states(names: list[str]) -> dict[str, BreakerState]:
    """Circuit-breaker state per source. Empty if Redis can't be reached."""
    if not names:
        return {}
    redis = Redis.from_url(
        get_settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=_BREAKER_TIMEOUT_S,
        socket_timeout=_BREAKER_TIMEOUT_S,
    )
    try:
        states = await asyncio.wait_for(
            asyncio.gather(*(CircuitBreaker(n, redis).current_state() for n in names)),
            timeout=_BREAKER_TIMEOUT_S * 2,
        )
        return {
            name: state  # type: ignore[misc]
            for name, state in zip(names, states)
            if state in ("closed", "half_open", "open")
        }
    except Exception:
        logger.info("Circuit-breaker state unavailable; analytics omits it")
        return {}
    finally:
        try:
            await redis.aclose()
        except Exception:
            pass


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in get_db(request):
        yield session


async def _count(db: AsyncSession, stmt: Any) -> int:
    return int((await db.execute(stmt)).scalar_one() or 0)


@router.get("/analytics", response_model=AnalyticsResponse)
async def analytics(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> AnalyticsResponse:
    now = datetime.now(timezone.utc)
    starts = week_starts(now)

    own_sessions = ResearchSession.user_id == user.id
    total_sessions = await _count(
        db, select(func.count()).select_from(ResearchSession).where(own_sessions)
    )
    total_queries = await _count(
        db,
        select(func.count())
        .select_from(ResearchTurn)
        .join(ResearchSession, ResearchSession.id == ResearchTurn.session_id)
        .where(own_sessions),
    )

    turns = (
        await db.execute(
            select(ResearchTurn.created_at, ResearchTurn.metrics)
            .join(ResearchSession, ResearchSession.id == ResearchTurn.session_id)
            .where(own_sessions)
            .order_by(desc(ResearchTurn.created_at))
            .limit(MAX_TURNS)
        )
    ).all()
    cache, research_by_week, raw_sources = summarize_turns(
        ((t.created_at, t.metrics) for t in turns), starts
    )

    states = await breaker_states(sorted(raw_sources))
    source_performance = {
        name: SourcePerformance(
            avg_latency_ms=_mean(entry["latencies"]),
            success_rate=round(entry["ok"] / entry["runs"], 4)
            if entry["runs"]
            else 0.0,
            runs=entry["runs"],
            circuit_breaker=states.get(name),
        )
        for name, entry in sorted(raw_sources.items())
    }

    entity_times = sorted(
        _aware(t)
        for t in (
            await db.execute(
                select(KnowledgeEntity.first_seen).where(
                    KnowledgeEntity.user_id == user.id
                )
            )
        ).scalars()
    )
    edge_times = sorted(
        _aware(t)
        for t in (
            await db.execute(
                select(KnowledgeRelationship.created_at).where(
                    KnowledgeRelationship.user_id == user.id
                )
            )
        ).scalars()
    )
    session_times = sorted(
        _aware(t)
        for t in (
            await db.execute(select(ResearchSession.created_at).where(own_sessions))
        ).scalars()
    )
    # Running totals at the end of each week (the graph's growth).
    knowledge_by_week = [
        KnowledgeWeek(
            week=iso_week(start),
            nodes=_count_before(entity_times, start + timedelta(weeks=1)),
            edges=_count_before(edge_times, start + timedelta(weeks=1)),
            sessions=_count_before(session_times, start + timedelta(weeks=1)),
        )
        for start in starts
    ]

    top = (
        await db.execute(
            select(
                KnowledgeEntity.name,
                KnowledgeEntity.mention_count,
                KnowledgeEntity.type,
            )
            .where(KnowledgeEntity.user_id == user.id)
            .order_by(desc(KnowledgeEntity.mention_count), KnowledgeEntity.name)
            .limit(TOP_ENTITIES)
        )
    ).all()

    return AnalyticsResponse(
        total_sessions=total_sessions,
        total_queries=total_queries,
        total_entities=len(entity_times),
        knowledge_graph_stats=GraphStats(
            nodes=len(entity_times), edges=len(edge_times)
        ),
        cache_stats=cache,
        research_by_week=research_by_week,
        source_performance=source_performance,
        top_entities=[
            TopEntity(name=r.name, mentions=r.mention_count, type=r.type) for r in top
        ],
        knowledge_by_week=knowledge_by_week,
    )
