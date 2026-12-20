"""Sharing a research session with other people (CP-3.9.2, CP-3.9.3).

The owner creates a link with a role. Whoever opens it signed in
(``GET /sessions/{id}?share=<token>``) becomes a collaborator with that role;
signed-out visitors can read the session. Access rules live in
``app/api/access.py``.
"""

from __future__ import annotations

import secrets
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.access import load_session_for
from app.api.dependencies import get_current_user, get_db
from app.config import get_settings
from app.db.models import SessionCollaborator, SessionShareLink, User

router = APIRouter(prefix="/api/v1", tags=["sharing"])

ShareRole = Literal["viewer", "editor"]


class ShareRequest(BaseModel):
    role: ShareRole = "viewer"


class CollaboratorOut(BaseModel):
    id: UUID
    email: Optional[str]
    name: Optional[str] = None
    role: ShareRole
    joined_at: datetime


class ShareResponse(BaseModel):
    url: str
    token: str
    role: ShareRole
    collaborators: list[CollaboratorOut]


class CollaboratorsResponse(BaseModel):
    collaborators: list[CollaboratorOut]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in get_db(request):
        yield session


async def _collaborators(db: AsyncSession, session_id: UUID) -> list[CollaboratorOut]:
    rows = (
        await db.execute(
            select(SessionCollaborator, User)
            .join(User, User.id == SessionCollaborator.user_id)
            .where(SessionCollaborator.session_id == session_id)
            .order_by(SessionCollaborator.created_at)
        )
    ).all()
    return [
        CollaboratorOut(
            id=user.id,
            email=user.email,
            role="editor" if collab.role == "editor" else "viewer",
            joined_at=collab.created_at,
        )
        for collab, user in rows
    ]


@router.post("/sessions/{session_id}/share", response_model=ShareResponse)
async def share_session(
    session_id: UUID,
    body: ShareRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> ShareResponse:
    """Create (or reuse) a share link that grants ``role``. Owner only."""
    await load_session_for(db, session_id, user, "owner")
    link = (
        await db.execute(
            select(SessionShareLink)
            .where(
                SessionShareLink.session_id == session_id,
                SessionShareLink.role == body.role,
                SessionShareLink.revoked_at.is_(None),
            )
            .order_by(desc(SessionShareLink.created_at))
            .limit(1)
        )
    ).scalar_one_or_none()
    if link is None:
        now = _now()
        link = SessionShareLink(
            id=uuid.uuid4(),
            session_id=session_id,
            token=secrets.token_urlsafe(24),
            role=body.role,
            created_by=user.id,
            created_at=now,
            updated_at=now,
        )
        db.add(link)
        await db.commit()

    base = get_settings().frontend_url.rstrip("/")
    return ShareResponse(
        url=f"{base}/session/{session_id}?share={link.token}",
        token=link.token,
        role=body.role,
        collaborators=await _collaborators(db, session_id),
    )


@router.delete("/sessions/{session_id}/share", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_share_links(
    session_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    """Stop every share link working. People who already joined keep access
    until they're removed. Owner only."""
    await load_session_for(db, session_id, user, "owner")
    now = _now()
    await db.execute(
        update(SessionShareLink)
        .where(
            SessionShareLink.session_id == session_id,
            SessionShareLink.revoked_at.is_(None),
        )
        .values(revoked_at=now, updated_at=now)
    )
    await db.commit()


@router.get(
    "/sessions/{session_id}/collaborators", response_model=CollaboratorsResponse
)
async def list_collaborators(
    session_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> CollaboratorsResponse:
    await load_session_for(db, session_id, user, "viewer")
    return CollaboratorsResponse(collaborators=await _collaborators(db, session_id))


@router.delete(
    "/sessions/{session_id}/collaborators/{collaborator_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_collaborator(
    session_id: UUID,
    collaborator_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    """The owner removes someone, or a collaborator leaves."""
    _, role = await load_session_for(db, session_id, user, "viewer")
    if role != "owner" and collaborator_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You need owner access to do that",
        )
    collaborator = await db.get(SessionCollaborator, (session_id, collaborator_id))
    if collaborator is None:
        raise HTTPException(status_code=404, detail="Collaborator not found")
    await db.delete(collaborator)
    await db.commit()
