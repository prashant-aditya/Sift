"""Creating in-app notifications (scheduled briefings now, suggestions later)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Notification

KNOWLEDGE_UPDATE = "knowledge_update"
PROACTIVE_RESEARCH = "proactive_research"
CONTRADICTION_FOUND = "contradiction_found"


def add_notification(
    db: AsyncSession,
    *,
    user_id: UUID,
    type: str,
    title: str,
    body: str = "",
    session_id: UUID | None = None,
    suggestion_id: UUID | None = None,
    suggestion_query: str | None = None,
) -> Notification:
    """Add a notification to ``db``; the caller commits."""
    now = datetime.now(timezone.utc)
    notification = Notification(
        id=uuid.uuid4(),
        user_id=user_id,
        type=type,
        title=title[:255],
        body=body,
        session_id=session_id,
        suggestion_id=suggestion_id,
        suggestion_query=suggestion_query,
        is_read=False,
        created_at=now,
        updated_at=now,
    )
    db.add(notification)
    return notification
