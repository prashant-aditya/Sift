"""Export endpoints: one session (Markdown / JSON) or the whole knowledge
graph (Obsidian vault ZIP / JSON)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_current_user
from app.db.models import ResearchSession, ResearchTurn, User
from app.knowledge.export import (
    ExportSession,
    ExportTurn,
    build_obsidian_vault,
    dumps_json,
    knowledge_to_json,
    safe_filename,
    session_to_json,
    session_to_markdown,
)
from app.knowledge.graph import KnowledgeGraph

router = APIRouter(prefix="/api/v1", tags=["export"])

# The vault holds every entity; keep it bounded for very large graphs.
MAX_EXPORT_ENTITIES = 5000


def _sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sm = getattr(request.app.state, "db_sessionmaker", None)
    if sm is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not configured",
        )
    return sm


def _attachment(body: bytes, *, filename: str, media_type: str) -> Response:
    ascii_name = filename.encode("ascii", "ignore").decode() or "export"
    ascii_name = ascii_name.replace('"', "")
    return Response(
        content=body,
        media_type=media_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_name}"; '
                f"filename*=UTF-8''{quote(filename)}"
            ),
            "Cache-Control": "no-store",
        },
    )


async def _load_sessions(
    db: AsyncSession, sessions: list[ResearchSession]
) -> list[ExportSession]:
    if not sessions:
        return []
    ids = [s.id for s in sessions]
    turns = (
        (
            await db.execute(
                select(ResearchTurn)
                .where(ResearchTurn.session_id.in_(ids))
                .order_by(ResearchTurn.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    by_session: dict[UUID, list[ExportTurn]] = {}
    for t in turns:
        by_session.setdefault(t.session_id, []).append(
            ExportTurn(
                id=str(t.id),
                query=t.query,
                answer=t.answer,
                citations=list(t.citations or []),
                created_at=t.created_at,
                metrics=dict(t.metrics or {}),
            )
        )
    return [
        ExportSession(
            id=str(s.id),
            name=s.name,
            status=s.status,
            created_at=s.created_at,
            updated_at=s.updated_at,
            turns=by_session.get(s.id, []),
        )
        for s in sessions
    ]


@router.get("/sessions/{session_id}/export")
async def export_session(
    session_id: UUID,
    request: Request,
    format: Literal["markdown", "json"] = Query("markdown"),
    user: User = Depends(get_current_user),
) -> Response:
    """Download one session as Markdown or JSON."""
    sm = _sessionmaker(request)
    async with sm() as db:
        session = await db.get(ResearchSession, session_id)
        if session is None or session.user_id != user.id:
            raise HTTPException(status_code=404, detail="Session not found")
        (exported,) = await _load_sessions(db, [session])

    graph = await KnowledgeGraph(sm).get_session_graph(
        user_id=user.id, session_id=session_id
    )
    now = datetime.now(timezone.utc)
    base = safe_filename(exported.name, fallback=f"session-{session_id}")
    if format == "json":
        return _attachment(
            dumps_json(session_to_json(exported, graph=graph, exported_at=now)),
            filename=f"{base}.json",
            media_type="application/json",
        )
    return _attachment(
        session_to_markdown(exported, entities=graph.nodes, exported_at=now).encode(
            "utf-8"
        ),
        filename=f"{base}.md",
        media_type="text/markdown; charset=utf-8",
    )


@router.get("/knowledge/export", tags=["knowledge"])
async def export_knowledge(
    request: Request,
    format: Literal["obsidian", "json"] = Query("obsidian"),
    user: User = Depends(get_current_user),
) -> Response:
    """Download the whole knowledge graph: an Obsidian vault (ZIP) with a
    note per entity and per session, or raw JSON."""
    sm = _sessionmaker(request)
    graph = await KnowledgeGraph(sm).get_full_graph(
        user_id=user.id, max_nodes=MAX_EXPORT_ENTITIES
    )
    async with sm() as db:
        rows = (
            (
                await db.execute(
                    select(ResearchSession)
                    .where(
                        ResearchSession.user_id == user.id,
                        ResearchSession.status != "archived",
                    )
                    .order_by(ResearchSession.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        sessions = await _load_sessions(db, list(rows))

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%d")
    if format == "json":
        return _attachment(
            dumps_json(knowledge_to_json(graph, sessions, exported_at=now)),
            filename=f"sift-knowledge-{stamp}.json",
            media_type="application/json",
        )
    return _attachment(
        build_obsidian_vault(graph, sessions, exported_at=now),
        filename=f"sift-obsidian-vault-{stamp}.zip",
        media_type="application/zip",
    )
