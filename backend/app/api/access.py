"""Who may do what with a research session.

Roles, weakest first:

* ``viewer`` reads the session, its graph and exports.
* ``editor`` also adds follow-up questions.
* ``owner`` also renames, archives and shares it.

A caller with no role gets 404, so sessions they can't see don't reveal that
they exist. A caller whose role is too weak gets 403.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ResearchSession, SessionCollaborator, SessionShareLink, User

Role = Literal["viewer", "editor", "owner"]

ROLE_RANK: dict[str, int] = {"viewer": 1, "editor": 2, "owner": 3}


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def session_role(
    db: AsyncSession, session: ResearchSession, user: User | None
) -> Role | None:
    """The caller's role on ``session``, or None without access."""
    if user is None:
        return None
    if session.user_id is not None and session.user_id == user.id:
        return "owner"
    collaborator = await db.get(SessionCollaborator, (session.id, user.id))
    if collaborator is None:
        return None
    return "editor" if collaborator.role == "editor" else "viewer"


async def load_session_for(
    db: AsyncSession,
    session_id: UUID,
    user: User,
    need: Role = "viewer",
) -> tuple[ResearchSession, Role]:
    """Load a session the caller may use at the ``need`` level."""
    session = await db.get(ResearchSession, session_id)
    role = await session_role(db, session, user) if session is not None else None
    if session is None or role is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if ROLE_RANK[role] < ROLE_RANK[need]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You need {need} access to do that",
        )
    return session, role


async def active_share_link(
    db: AsyncSession, session_id: UUID, token: str | None
) -> SessionShareLink | None:
    """The unrevoked share link ``token`` for this session, if any."""
    token = (token or "").strip()
    if not token:
        return None
    stmt = select(SessionShareLink).where(
        SessionShareLink.session_id == session_id,
        SessionShareLink.token == token,
        SessionShareLink.revoked_at.is_(None),
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def join_via_share_link(
    db: AsyncSession, session: ResearchSession, user: User, link: SessionShareLink
) -> Role:
    """Give a signed-in user the link's role. Never lowers an existing role."""
    current = await session_role(db, session, user)
    if current == "owner":
        return "owner"
    link_role: Role = "editor" if link.role == "editor" else "viewer"
    if current is not None and ROLE_RANK[current] >= ROLE_RANK[link_role]:
        return current

    collaborator = await db.get(SessionCollaborator, (session.id, user.id))
    now = _now()
    if collaborator is None:
        db.add(
            SessionCollaborator(
                session_id=session.id,
                user_id=user.id,
                role=link_role,
                created_at=now,
                updated_at=now,
            )
        )
    else:
        collaborator.role = link_role
        collaborator.updated_at = now
    await db.commit()
    return link_role
