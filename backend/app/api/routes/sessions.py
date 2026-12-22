"""Research session CRUD endpoints (PostgreSQL-backed)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, desc, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.access import (
    Role,
    active_share_link,
    join_via_share_link,
    load_session_for,
)
from app.agents.trace import TurnTraceOut, load_turn_trace
from app.api.dependencies import get_current_user, get_optional_user
from app.db.models import AgentTrace, ResearchSession, ResearchTurn, SessionCollaborator
from app.db.models import User
from app.knowledge.graph import GraphData, KnowledgeGraph

router = APIRouter(prefix="/api/v1", tags=["sessions"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _require_sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sm = getattr(request.app.state, "db_sessionmaker", None)
    if sm is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not configured",
        )
    return sm


async def _db(request: Request) -> AsyncIterator[AsyncSession]:
    sm = _require_sessionmaker(request)
    async with sm() as session:
        yield session


class SessionListItem(BaseModel):
    id: UUID
    name: str
    status: str
    tags: list[str] = Field(default_factory=list)
    # The caller's role: "owner", or "viewer"/"editor" for shared sessions.
    role: Role = "owner"
    created_at: datetime
    updated_at: datetime


class TurnOut(BaseModel):
    id: UUID
    query: str
    answer: str
    citations: list[dict[str, Any]]
    metrics: dict[str, Any]
    #: The research agents saved a trace for this answer (Deep research),
    #: readable at `/sessions/{id}/turns/{turn_id}/trace`.
    has_trace: bool = False
    created_at: datetime
    updated_at: datetime


class SessionOut(BaseModel):
    id: UUID
    name: str
    status: str
    tags: list[str] = Field(default_factory=list)
    role: Role = "owner"
    created_at: datetime
    updated_at: datetime
    turns: list[TurnOut]


class PageMeta(BaseModel):
    page: int
    per_page: int


class SessionListResponse(BaseModel):
    data: list[SessionListItem]
    meta: PageMeta


class SessionRenameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    request: Request,
    user: User = Depends(get_current_user),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    include_archived: bool = Query(False),
    include_shared: bool = Query(
        False, description="Also list sessions others shared with you."
    ),
    db: AsyncSession = Depends(_db),
) -> SessionListResponse:
    stmt = select(ResearchSession, SessionCollaborator.role).outerjoin(
        SessionCollaborator,
        and_(
            SessionCollaborator.session_id == ResearchSession.id,
            SessionCollaborator.user_id == user.id,
        ),
    )
    if include_shared:
        stmt = stmt.where(
            or_(
                ResearchSession.user_id == user.id,
                SessionCollaborator.user_id == user.id,
            )
        )
    else:
        stmt = stmt.where(ResearchSession.user_id == user.id)
    if not include_archived:
        stmt = stmt.where(ResearchSession.status != "archived")
    stmt = (
        stmt.order_by(desc(ResearchSession.updated_at))
        .limit(per_page)
        .offset((page - 1) * per_page)
    )

    rows = (await db.execute(stmt)).all()
    return SessionListResponse(
        data=[
            SessionListItem(
                id=r.id,
                name=r.name,
                status=r.status,
                tags=list(r.tags or []),
                role=(
                    "owner"
                    if r.user_id == user.id
                    else ("editor" if collab_role == "editor" else "viewer")
                ),
                created_at=r.created_at,
                updated_at=r.updated_at,
            )
            for r, collab_role in rows
        ],
        meta=PageMeta(page=page, per_page=per_page),
    )


async def _session_out(
    db: AsyncSession, session: ResearchSession, role: Role
) -> SessionOut:
    session_id = session.id
    turns_stmt = (
        select(ResearchTurn)
        .where(ResearchTurn.session_id == session_id)
        .order_by(ResearchTurn.created_at.asc())
    )
    turns = (await db.execute(turns_stmt)).scalars().all()
    traced = set(
        (
            await db.execute(
                select(AgentTrace.turn_id)
                .where(AgentTrace.session_id == session_id)
                .distinct()
            )
        )
        .scalars()
        .all()
    )

    return SessionOut(
        id=session.id,
        name=session.name,
        status=session.status,
        tags=list(session.tags or []),
        role=role,
        created_at=session.created_at,
        updated_at=session.updated_at,
        turns=[
            TurnOut(
                id=t.id,
                query=t.query,
                answer=t.answer,
                citations=t.citations or [],
                metrics=t.metrics or {},
                has_trace=t.id in traced,
                created_at=t.created_at,
                updated_at=t.updated_at,
            )
            for t in turns
        ],
    )


@router.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(
    session_id: UUID,
    request: Request,
    share: str | None = Query(
        None,
        max_length=128,
        description="Share-link token. Signed-in callers join the session with "
        "the link's role; signed-out callers can read it.",
    ),
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(_db),
) -> SessionOut:
    link = await active_share_link(db, session_id, share) if share else None
    session = await db.get(ResearchSession, session_id) if link else None

    if user is None:
        if link is None or session is None:
            if share:
                raise HTTPException(status_code=404, detail="Session not found")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Not authenticated",
                headers={"WWW-Authenticate": "Bearer"},
            )
        # Reading only: changing a session needs an account.
        return await _session_out(db, session, "viewer")

    if link is not None and session is not None:
        role = await join_via_share_link(db, session, user, link)
        return await _session_out(db, session, role)

    session, role = await load_session_for(db, session_id, user, "viewer")
    return await _session_out(db, session, role)


@router.patch("/sessions/{session_id}", response_model=SessionOut)
async def rename_session(
    session_id: UUID,
    body: SessionRenameRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> SessionOut:
    session, _ = await load_session_for(db, session_id, user, "owner")

    session.name = body.name
    session.updated_at = _utcnow()
    await db.commit()
    await db.refresh(session)
    return await _session_out(db, session, "owner")


@router.delete("/sessions/{session_id}", status_code=204)
async def archive_session(
    session_id: UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> None:
    session, _ = await load_session_for(db, session_id, user, "owner")

    session.status = "archived"
    session.archived_at = _utcnow()
    session.updated_at = _utcnow()
    await db.commit()
    return None


@router.get(
    "/sessions/{session_id}/graph", response_model=GraphData, tags=["knowledge"]
)
async def session_graph(
    session_id: UUID,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> GraphData:
    """Entities and relationships extracted from one research session.

    Collaborators see the owner's graph for the session."""
    session, _ = await load_session_for(db, session_id, user, "viewer")
    owner_id = session.user_id
    # The graph opens its own session; needing two connections at once can
    # use up the pool under load.
    await db.close()
    if owner_id is None:
        return GraphData(nodes=[], edges=[])
    graph = KnowledgeGraph(_require_sessionmaker(request))
    return await graph.get_session_graph(user_id=owner_id, session_id=session_id)


@router.get(
    "/sessions/{session_id}/turns/{turn_id}/trace",
    response_model=TurnTraceOut,
    tags=["agents"],
)
async def turn_trace(
    session_id: UUID,
    turn_id: UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(_db),
) -> TurnTraceOut:
    """Every decision the research agents made for one answer (CP-4.5.4):
    who was dispatched and why, and each agent's steps. 404 when the answer
    came from Quick or Standard research (no agent ran)."""
    await load_session_for(db, session_id, user, "viewer")
    trace = await load_turn_trace(db, session_id=session_id, turn_id=turn_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="No agent trace for this answer")
    return trace
