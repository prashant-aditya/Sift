"""Scheduled research CRUD (CP-3.7.4).

Responses use the frontend's ``ResearchSchedule`` shape
(``frontend/src/lib/schedules.ts``) plus ``depth`` and ``next_run``.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_db
from app.db.models import ResearchSchedule, User
from app.scheduling import next_run

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["schedules"])

MAX_TOPICS = 10
MAX_TOPIC_CHARS = 200

Frequency = Literal["daily", "weekly"]
Depth = Literal["quick", "standard", "deep"]


def _clean_topics(value: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in value:
        topic = " ".join(str(raw).split())
        if not topic:
            continue
        if len(topic) > MAX_TOPIC_CHARS:
            raise ValueError(f"Topics can be at most {MAX_TOPIC_CHARS} characters")
        seen.setdefault(topic, None)
    topics = list(seen)
    if not topics:
        raise ValueError("At least one topic is required")
    if len(topics) > MAX_TOPICS:
        raise ValueError(f"At most {MAX_TOPICS} topics per schedule")
    return topics


def _clean_sources(value: list[str]) -> list[str]:
    sources = list(dict.fromkeys(s.strip().lower() for s in value if s.strip()))
    if not sources:
        raise ValueError("Select at least one source")
    return sources


class ScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_template: str = Field(..., min_length=1, max_length=500)
    topics: list[str]
    frequency: Frequency = "daily"
    sources: list[str]
    depth: Depth = "standard"

    @field_validator("query_template")
    @classmethod
    def _template(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Query template is required")
        return value

    @field_validator("topics")
    @classmethod
    def _topics(cls, value: list[str]) -> list[str]:
        return _clean_topics(value)

    @field_validator("sources")
    @classmethod
    def _sources(cls, value: list[str]) -> list[str]:
        return _clean_sources(value)


class SchedulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query_template: Optional[str] = Field(None, min_length=1, max_length=500)
    topics: Optional[list[str]] = None
    frequency: Optional[Frequency] = None
    sources: Optional[list[str]] = None
    depth: Optional[Depth] = None
    is_active: Optional[bool] = None

    @field_validator("query_template")
    @classmethod
    def _template(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("Query template is required")
        return value

    @field_validator("topics")
    @classmethod
    def _topics(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return None if value is None else _clean_topics(value)

    @field_validator("sources")
    @classmethod
    def _sources(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return None if value is None else _clean_sources(value)


class ScheduleOut(BaseModel):
    id: UUID
    query_template: str
    topics: list[str]
    frequency: Frequency
    sources: list[str]
    depth: Depth
    is_active: bool
    last_run: Optional[datetime]
    # The next 07:00 UTC slot that will run it; null while paused.
    next_run: Optional[datetime]
    created_at: datetime
    updated_at: datetime


class RunQueued(BaseModel):
    queued: bool
    schedule_id: UUID


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _out(schedule: ResearchSchedule) -> ScheduleOut:
    return ScheduleOut(
        id=schedule.id,
        query_template=schedule.query_template,
        topics=list(schedule.topics or []),
        frequency="weekly" if schedule.frequency == "weekly" else "daily",
        sources=list(schedule.sources or []),
        depth=schedule.depth if schedule.depth in ("quick", "deep") else "standard",  # type: ignore[arg-type]
        is_active=schedule.is_active,
        last_run=schedule.last_run,
        next_run=next_run(schedule, _now()),
        created_at=schedule.created_at,
        updated_at=schedule.updated_at,
    )


def _check_sources(request: Request, sources: list[str]) -> None:
    """Reject source names the server doesn't know (when it has a registry)."""
    registry = getattr(request.app.state, "source_registry", None)
    if registry is None:
        return
    known = {a.name for a in registry.get_all()}
    unknown = [s for s in sources if s not in known]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown source(s): {', '.join(unknown)}",
        )


async def _own_schedule(
    db: AsyncSession, schedule_id: UUID, user: User
) -> ResearchSchedule:
    schedule = await db.get(ResearchSchedule, schedule_id)
    if schedule is None or schedule.user_id != user.id:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return schedule


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in get_db(request):
        yield session


@router.get("/schedules", response_model=list[ScheduleOut])
async def list_schedules(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> list[ScheduleOut]:
    rows = (
        (
            await db.execute(
                select(ResearchSchedule)
                .where(ResearchSchedule.user_id == user.id)
                .order_by(desc(ResearchSchedule.created_at))
            )
        )
        .scalars()
        .all()
    )
    return [_out(s) for s in rows]


@router.post(
    "/schedules", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED
)
async def create_schedule(
    body: ScheduleIn,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> ScheduleOut:
    _check_sources(request, body.sources)
    now = _now()
    schedule = ResearchSchedule(
        id=uuid.uuid4(),
        user_id=user.id,
        query_template=body.query_template,
        topics=body.topics,
        frequency=body.frequency,
        sources=body.sources,
        depth=body.depth,
        is_active=True,
        last_run=None,
        last_results={},
        created_at=now,
        updated_at=now,
    )
    db.add(schedule)
    await db.commit()
    await db.refresh(schedule)
    return _out(schedule)


@router.patch("/schedules/{schedule_id}", response_model=ScheduleOut)
async def update_schedule(
    schedule_id: UUID,
    body: SchedulePatch,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> ScheduleOut:
    schedule = await _own_schedule(db, schedule_id, user)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "sources" in changes:
        _check_sources(request, changes["sources"])
    for key, value in changes.items():
        setattr(schedule, key, value)
    schedule.updated_at = _now()
    await db.commit()
    await db.refresh(schedule)
    return _out(schedule)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_schedule(
    schedule_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    schedule = await _own_schedule(db, schedule_id, user)
    # Sessions it created stay; their schedule_id is cleared (ON DELETE SET NULL).
    await db.delete(schedule)
    await db.commit()


@router.post(
    "/schedules/{schedule_id}/run",
    response_model=RunQueued,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_schedule_now(
    schedule_id: UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> RunQueued:
    """Queue a run right away instead of waiting for 07:00 UTC."""
    schedule = await _own_schedule(db, schedule_id, user)
    celery = getattr(request.app.state, "celery_app", None)
    if celery is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Background worker not configured",
        )
    try:
        celery.send_task(
            "workers.scheduled.run_schedule",
            kwargs={"schedule_id": str(schedule.id), "force": True},
            queue="background",
        )
    except Exception as exc:
        logger.exception("Could not queue schedule %s", schedule.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Background worker unavailable",
        ) from exc
    return RunQueued(queued=True, schedule_id=schedule.id)
