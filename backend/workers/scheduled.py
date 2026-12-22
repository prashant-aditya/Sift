"""Scheduled research briefings (CP-3.7.2, CP-3.7.3) and the weekly
proactive analysis (CP-4.6.4).

Celery Beat runs ``run_scheduled_research`` daily at 07:00 UTC. It queues one
``run_schedule`` task per schedule that is due. Each run researches every
topic with the normal pipeline, saves each answer as a session tagged
``scheduled``, compares the sources with the previous run, and leaves the
user a notification saying what's new.

On Mondays at 06:00 UTC, ``analyze_knowledge_gaps`` queues one
``analyze_user_knowledge`` task per active user: the proactive agent looks
through their knowledge graph and saves research suggestions. All of it runs
on the ``background`` queue, away from live research.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents.proactive import active_user_ids, analyze_user
from app.config import get_settings
from app.db.models import ResearchSchedule, ResearchSession
from app.db.session import create_engine, create_sessionmaker
from app.notifications import KNOWLEDGE_UPDATE, add_notification
from app.observability import annotate, annotate_trace, set_summary, span, traced
from app.scheduling import build_query, is_due
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)

SCHEDULED_TAG = "scheduled"
_MAX_URLS_PER_TOPIC = 50
_TITLE_TEMPLATE_CHARS = 60

T = TypeVar("T")
SessionMaker = async_sessionmaker[AsyncSession]


@dataclass
class TopicRun:
    topic: str
    query: str
    session_id: str | None = None
    urls: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.session_id is not None and self.error is None


def _unique_urls(citations: list[dict[str, Any]]) -> list[str]:
    seen: dict[str, None] = {}
    for citation in citations:
        url = str(citation.get("url") or "").strip()
        if url:
            seen.setdefault(url, None)
    return list(seen)[:_MAX_URLS_PER_TOPIC]


@traced("schedules.find_due", inputs=(), output=False)
async def due_schedule_ids(sessionmaker: SessionMaker, now: datetime) -> list[str]:
    """Ids of the active schedules the beat slot at ``now`` should run."""
    async with sessionmaker() as db:
        rows = (
            (
                await db.execute(
                    select(ResearchSchedule).where(ResearchSchedule.is_active.is_(True))
                )
            )
            .scalars()
            .all()
        )
    return [str(s.id) for s in rows if is_due(s, now)]


@traced("schedule.topic", inputs=(), output=False)
async def _research_topic(
    orchestrator: Any,
    run: TopicRun,
    *,
    sources: list[str] | None,
    depth: str,
    user_id: UUID,
) -> None:
    annotate(topic=run.topic, query=run.query)
    try:
        async for event in orchestrator.research(
            run.query, sources, depth, user_id=user_id
        ):
            name = event.get("event")
            if name not in ("complete", "error"):
                continue
            data = json.loads(event.get("data") or "{}")
            if name == "complete":
                run.session_id = data.get("session_id") or run.session_id
                run.urls = _unique_urls(data.get("citations") or [])
            else:
                run.error = str(data.get("message") or "Research failed")
    except Exception as exc:  # one failed topic must not stop the others
        logger.exception("Scheduled research failed for topic=%r", run.topic)
        run.error = str(exc) or type(exc).__name__
    annotate(session_id=run.session_id, sources=len(run.urls), error=run.error)


def _summary(
    frequency: str, template: str, runs: list[TopicRun], new_by_topic: dict[str, int]
) -> tuple[str, str]:
    label = "weekly" if frequency == "weekly" else "daily"
    short = " ".join(template.replace("{topic}", "…").split())
    if len(short) > _TITLE_TEMPLATE_CHARS:
        short = short[: _TITLE_TEMPLATE_CHARS - 1].rstrip() + "…"
    if all(r.ok for r in runs):
        title = f"Your {label} briefing is ready: {short}"
    elif any(r.ok for r in runs):
        title = f"Your {label} briefing finished with errors: {short}"
    else:
        title = f"Your {label} briefing failed: {short}"

    parts: list[str] = []
    for run in runs:
        if run.ok:
            new = new_by_topic.get(run.topic)
            if new is None:
                parts.append(f"{run.topic}: {len(run.urls)} sources (first run)")
            else:
                parts.append(f"{run.topic}: {new} new source{'s' if new != 1 else ''}")
        else:
            parts.append(f"{run.topic}: failed ({run.error or 'no answer'})")
    return title, " · ".join(parts)


async def run_schedule_once(
    schedule_id: UUID,
    *,
    sessionmaker: SessionMaker,
    make_orchestrator: Callable[[], Any],
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run one schedule now. ``force`` skips the due check ("Run now")."""
    now = now or datetime.now(timezone.utc)
    async with sessionmaker() as db:
        schedule = await db.get(ResearchSchedule, schedule_id)
        if schedule is None:
            return {"status": "missing"}
        if not force and not is_due(schedule, now):
            return {"status": "not_due"}
        user_id = schedule.user_id
        template = schedule.query_template
        topics = [t for t in (schedule.topics or []) if str(t).strip()]
        sources = list(schedule.sources or []) or None
        depth = schedule.depth or "standard"
        frequency = schedule.frequency
        annotate_trace(user_id=str(user_id), query=template[:160])
        previous: dict[str, list[str]] = dict(schedule.last_results or {})
        # Claim the slot before the long research, so an overlapping beat run
        # doesn't start the same schedule twice.
        schedule.last_run = now
        await db.commit()

    orchestrator = make_orchestrator()
    runs = [TopicRun(topic=t, query=build_query(template, t)) for t in topics]
    for run in runs:
        await _research_topic(
            orchestrator, run, sources=sources, depth=depth, user_id=user_id
        )
    drain = getattr(orchestrator, "drain_background_tasks", None)
    if drain is not None:
        await drain()

    with span("schedule.save_results"):
        return await _save_results(
            schedule_id,
            runs,
            previous,
            sessionmaker=sessionmaker,
            frequency=frequency,
            template=template,
            user_id=user_id,
        )


async def _save_results(
    schedule_id: UUID,
    runs: list[TopicRun],
    previous: dict[str, list[str]],
    *,
    sessionmaker: SessionMaker,
    frequency: str,
    template: str,
    user_id: UUID,
) -> dict[str, Any]:
    """Compare each topic with its previous run, save, and notify the user."""
    async with sessionmaker() as db:
        schedule = await db.get(ResearchSchedule, schedule_id)
        if schedule is None:  # deleted while running
            return {"status": "deleted"}

        results = dict(previous)
        new_by_topic: dict[str, int] = {}
        first_session: UUID | None = None
        for run in runs:
            if not run.ok:
                continue
            session_uuid = UUID(str(run.session_id))
            first_session = first_session or session_uuid
            session = await db.get(ResearchSession, session_uuid)
            if session is not None:
                tags = list(session.tags or [])
                if SCHEDULED_TAG not in tags:
                    tags.append(SCHEDULED_TAG)
                session.tags = tags
                session.schedule_id = schedule.id
            if run.topic in previous:
                seen = set(previous[run.topic])
                new_by_topic[run.topic] = sum(1 for u in run.urls if u not in seen)
            results[run.topic] = run.urls

        schedule.last_results = results
        title, body = _summary(frequency, template, runs, new_by_topic)
        add_notification(
            db,
            user_id=user_id,
            type=KNOWLEDGE_UPDATE,
            title=title,
            body=body,
            session_id=first_session,
        )
        await db.commit()

    set_summary(
        topics=len(runs),
        completed=sum(1 for r in runs if r.ok),
        new_sources=sum(new_by_topic.values()),
    )
    return {
        "status": "ok",
        "topics": len(runs),
        "completed": sum(1 for r in runs if r.ok),
        "failed": sum(1 for r in runs if not r.ok),
        "new_sources": sum(new_by_topic.values()),
        "session_ids": [r.session_id for r in runs if r.ok],
    }


async def _with_db(fn: Callable[[SessionMaker], Awaitable[T]]) -> T:
    engine = create_engine(get_settings())
    try:
        return await fn(create_sessionmaker(engine))
    finally:
        await engine.dispose()


@celery_app.task(name="workers.scheduled.run_scheduled_research")
def run_scheduled_research() -> dict[str, Any]:
    """Celery Beat entry point (07:00 UTC): queue every due schedule."""
    now = datetime.now(timezone.utc)
    ids = asyncio.run(_with_db(lambda sm: due_schedule_ids(sm, now)))
    for schedule_id in ids:
        run_schedule.apply_async(kwargs={"schedule_id": schedule_id})
    logger.info("Queued %d scheduled research run(s)", len(ids))
    return {"queued": len(ids), "schedule_ids": ids}


# Up to 10 topics of full research each, plus knowledge extraction.
@celery_app.task(
    name="workers.scheduled.run_schedule", soft_time_limit=1500, time_limit=1560
)
def run_schedule(*, schedule_id: str, force: bool = False) -> dict[str, Any]:
    """Run one schedule's topics and record the results."""
    from app.core.factory import build_orchestrator

    return asyncio.run(
        _with_db(
            lambda sm: run_schedule_once(
                UUID(schedule_id),
                sessionmaker=sm,
                make_orchestrator=lambda: build_orchestrator(db_sessionmaker=sm),
                force=force,
            )
        )
    )


@celery_app.task(name="workers.scheduled.analyze_knowledge_gaps")
def analyze_knowledge_gaps() -> dict[str, Any]:
    """Celery Beat entry point (Mondays 06:00 UTC): analyse each active user."""
    now = datetime.now(timezone.utc)
    ids = asyncio.run(_with_db(lambda sm: active_user_ids(sm, now)))
    for user_id in ids:
        analyze_user_knowledge.apply_async(kwargs={"user_id": user_id})
    logger.info("Queued proactive analysis for %d user(s)", len(ids))
    return {"queued": len(ids), "user_ids": ids}


@celery_app.task(
    name="workers.scheduled.analyze_user_knowledge", soft_time_limit=120, time_limit=150
)
def analyze_user_knowledge(*, user_id: str) -> dict[str, Any]:
    """Save new suggestions for one user and notify them about the new ones."""
    return asyncio.run(
        _with_db(lambda sm: analyze_user(sm, UUID(user_id), notify=True))
    )
