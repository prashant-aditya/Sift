"""Proactive research suggestions (Sprint 13, CP-4.6.3, CP-4.7.x).

- ``GET /suggestions``: suggestions with the reasoning behind each.
- ``POST /suggestions/{id}/execute``: run one. Streams the same SSE events as
  ``POST /research``; the session is tagged ``proactive``, the suggestion is
  marked executed and the user gets a notification when the answer is saved.
- ``POST /suggestions/{id}/dismiss`` and ``POST /suggestions/refresh`` (look
  for new suggestions now rather than waiting for the weekly run) are extras.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import datetime, timezone
from typing import Any, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sse_starlette.sse import EventSourceResponse

from app.agents.proactive import (
    DISMISSED,
    EXECUTED,
    PENDING,
    PROACTIVE_TAG,
    SUGGESTION_STATUSES,
    analyze_user,
)
from app.api.dependencies import get_current_user, get_db
from app.api.routes.research import _build_orchestrator, _require_sessionmaker
from app.db.models import Notification, ResearchSession, ResearchSuggestion, User
from app.notifications import PROACTIVE_RESEARCH, add_notification

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["suggestions"])


class SuggestionOut(BaseModel):
    id: UUID
    type: str
    title: str
    reasoning: str
    suggested_query: str
    status: str
    entities: list[str]
    source_url: Optional[str]
    session_id: Optional[UUID]
    created_at: datetime
    executed_at: Optional[datetime]


class ExecuteRequest(BaseModel):
    sources: Optional[list[str]] = Field(
        default=None, description="Source names to search. None uses all available."
    )
    depth: Literal["quick", "standard", "deep"] = "standard"


def _out(row: ResearchSuggestion) -> SuggestionOut:
    details: dict[str, Any] = dict(row.details or {})
    return SuggestionOut(
        id=row.id,
        type=row.type,
        title=row.title,
        reasoning=row.reasoning,
        suggested_query=row.suggested_query,
        status=row.status,
        entities=[str(e) for e in details.get("entities") or []],
        source_url=details.get("story_url") or None,
        session_id=row.session_id,
        created_at=row.created_at,
        executed_at=row.executed_at,
    )


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in get_db(request):
        yield session


async def _pending(db: AsyncSession, user_id: UUID, limit: int) -> list[SuggestionOut]:
    rows = (
        (
            await db.execute(
                select(ResearchSuggestion)
                .where(
                    ResearchSuggestion.user_id == user_id,
                    ResearchSuggestion.status == PENDING,
                )
                .order_by(desc(ResearchSuggestion.created_at), ResearchSuggestion.rank)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [_out(r) for r in rows]


async def _owned(
    db: AsyncSession, suggestion_id: UUID, user: User
) -> ResearchSuggestion:
    row = await db.get(ResearchSuggestion, suggestion_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    return row


@router.get("/suggestions", response_model=list[SuggestionOut])
async def list_suggestions(
    status_filter: Literal[
        "pending", "executed", "dismissed", "expired", "all"
    ] = Query("pending", alias="status"),
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> list[SuggestionOut]:
    if status_filter == PENDING:
        return await _pending(db, user.id, limit)
    stmt = select(ResearchSuggestion).where(ResearchSuggestion.user_id == user.id)
    if status_filter in SUGGESTION_STATUSES:
        stmt = stmt.where(ResearchSuggestion.status == status_filter)
    stmt = stmt.order_by(
        desc(ResearchSuggestion.updated_at), ResearchSuggestion.rank
    ).limit(limit)
    return [_out(r) for r in (await db.execute(stmt)).scalars().all()]


@router.post("/suggestions/refresh", response_model=list[SuggestionOut])
async def refresh_suggestions(
    request: Request,
    limit: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> list[SuggestionOut]:
    """Analyse the knowledge graph now; returns the pending suggestions."""
    await analyze_user(_require_sessionmaker(request), user.id, notify=False)
    return await _pending(db, user.id, limit)


@router.post(
    "/suggestions/{suggestion_id}/dismiss", status_code=status.HTTP_204_NO_CONTENT
)
async def dismiss_suggestion(
    suggestion_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    row = await _owned(db, suggestion_id, user)
    if row.status == PENDING:
        row.status = DISMISSED
        row.updated_at = datetime.now(timezone.utc)
        await db.commit()


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


async def _record_execution(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    suggestion_id: UUID,
    user_id: UUID,
    complete: dict[str, Any],
) -> None:
    """Mark the suggestion executed, link its session, and notify (best effort)."""
    try:
        async with sessionmaker() as db:
            row = await db.get(ResearchSuggestion, suggestion_id)
            if row is None:
                return
            now = datetime.now(timezone.utc)
            session_id = _uuid(complete.get("session_id"))
            if (
                session_id is not None
                and await db.get(ResearchSession, session_id) is None
            ):
                session_id = None
            row.status = EXECUTED
            row.executed_at = now
            row.updated_at = now
            row.session_id = session_id
            # The suggestion's own notifications have done their job.
            await db.execute(
                update(Notification)
                .where(
                    Notification.user_id == user_id,
                    Notification.suggestion_id == suggestion_id,
                    Notification.is_read.is_(False),
                )
                .values(is_read=True, updated_at=now)
            )
            cited = len(complete.get("citations") or [])
            add_notification(
                db,
                user_id=user_id,
                type=PROACTIVE_RESEARCH,
                title=f"Suggested research is ready: {row.title}",
                body=(
                    f"Saved to your library with {cited} cited source"
                    f"{'' if cited == 1 else 's'}."
                ),
                session_id=session_id,
            )
            await db.commit()
    except Exception:
        logger.exception("Recording suggestion %s as executed failed", suggestion_id)


@router.post("/suggestions/{suggestion_id}/execute")
async def execute_suggestion(
    suggestion_id: UUID,
    request: Request,
    body: Optional[ExecuteRequest] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> EventSourceResponse:
    row = await _owned(db, suggestion_id, user)
    query = row.suggested_query
    title = row.title
    sessionmaker = _require_sessionmaker(request)
    options = body or ExecuteRequest()
    orchestrator = _build_orchestrator(request, db_sessionmaker=sessionmaker)

    async def stream() -> AsyncGenerator[dict[str, str], None]:
        async for event in orchestrator.research(
            query,
            options.sources,
            options.depth,
            user_id=user.id,
            tags=[PROACTIVE_TAG],
            session_name=title,
        ):
            if event.get("event") == "complete":
                try:
                    complete = json.loads(event.get("data") or "{}")
                except ValueError:
                    complete = {}
                # Before the client sees "complete", so a page that reloads
                # the suggestions right away no longer lists this one.
                await _record_execution(
                    sessionmaker,
                    suggestion_id=suggestion_id,
                    user_id=user.id,
                    complete=complete,
                )
            yield event

    return EventSourceResponse(stream())
