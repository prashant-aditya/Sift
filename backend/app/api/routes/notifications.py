"""In-app notifications (scheduled briefings; proactive suggestions in Sprint 13).

Responses use the frontend's ``Notification`` shape
(``frontend/src/types/notification.ts``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.dependencies import get_current_user, get_db
from app.db.models import Notification, User

router = APIRouter(prefix="/api/v1", tags=["notifications"])


class NotificationOut(BaseModel):
    id: UUID
    type: str
    title: str
    body: str
    session_id: Optional[UUID]
    suggestion_id: Optional[UUID]
    suggestion_query: Optional[str]
    is_read: bool
    created_at: datetime


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in get_db(request):
        yield session


@router.get("/notifications", response_model=list[NotificationOut])
async def list_notifications(
    unread: bool = Query(False, description="Only unread notifications."),
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> list[NotificationOut]:
    stmt = select(Notification).where(Notification.user_id == user.id)
    if unread:
        stmt = stmt.where(Notification.is_read.is_(False))
    stmt = stmt.order_by(desc(Notification.created_at)).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [
        NotificationOut(
            id=n.id,
            type=n.type,
            title=n.title,
            body=n.body,
            session_id=n.session_id,
            suggestion_id=n.suggestion_id,
            suggestion_query=n.suggestion_query,
            is_read=n.is_read,
            created_at=n.created_at,
        )
        for n in rows
    ]


@router.patch(
    "/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT
)
async def mark_read(
    notification_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    notification = await db.get(Notification, notification_id)
    if notification is None or notification.user_id != user.id:
        raise HTTPException(status_code=404, detail="Notification not found")
    if not notification.is_read:
        notification.is_read = True
        notification.updated_at = datetime.now(timezone.utc)
        await db.commit()


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.is_read.is_(False))
        .values(is_read=True, updated_at=datetime.now(timezone.utc))
    )
    await db.commit()
