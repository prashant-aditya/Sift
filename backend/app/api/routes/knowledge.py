"""Knowledge graph, search and cross-session recall endpoints."""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.dependencies import get_current_user
from app.db.models import User
from app.knowledge.graph import EntityMatch, GraphData, GraphNode, KnowledgeGraph
from app.knowledge.memory import (
    ConnectionPath,
    KnowledgeMemory,
    RecallHit,
    TimelineEntry,
)

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


class KnowledgeListResponse(BaseModel):
    data: list[GraphNode]


class EntityDetailResponse(BaseModel):
    entity: GraphNode
    graph: GraphData
    timeline: list[TimelineEntry]


class ConnectionsResponse(BaseModel):
    paths: list[ConnectionPath]


def _sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sm = getattr(request.app.state, "db_sessionmaker", None)
    if sm is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not configured",
        )
    return sm


def get_knowledge_graph(request: Request) -> KnowledgeGraph:
    return KnowledgeGraph(_sessionmaker(request))


def get_knowledge_memory(request: Request) -> KnowledgeMemory:
    state: Any = request.app.state
    vector_store = getattr(state, "vector_store", None)
    embedder = getattr(state, "embedder", None)
    if vector_store is None or embedder is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector store not configured",
        )
    sm = _sessionmaker(request)
    return KnowledgeMemory(sm, vector_store, embedder, KnowledgeGraph(sm))


@router.get("", response_model=KnowledgeListResponse)
async def list_knowledge(
    limit: int = Query(50, ge=1, le=500),
    user: User = Depends(get_current_user),
    graph: KnowledgeGraph = Depends(get_knowledge_graph),
) -> KnowledgeListResponse:
    """The user's most-mentioned entities."""
    full = await graph.get_full_graph(user_id=user.id, max_nodes=limit)
    return KnowledgeListResponse(data=full.nodes)


@router.get("/search", response_model=list[EntityMatch])
async def search_knowledge(
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(10, ge=1, le=50),
    user: User = Depends(get_current_user),
    graph: KnowledgeGraph = Depends(get_knowledge_graph),
) -> list[EntityMatch]:
    """Entities in the user's knowledge base matching *q*."""
    return await graph.search_entities(user_id=user.id, query=q, limit=limit)


@router.get("/recall", response_model=list[RecallHit])
async def recall_knowledge(
    q: str = Query(..., min_length=1, max_length=500),
    limit: int = Query(10, ge=1, le=50),
    recency: Literal["on", "off"] = Query("on"),
    user: User = Depends(get_current_user),
    memory: KnowledgeMemory = Depends(get_knowledge_memory),
) -> list[RecallHit]:
    """Passages from the user's past research sessions relevant to *q*."""
    return await memory.recall(
        user_id=user.id, query=q, limit=limit, recency=recency == "on"
    )


@router.get("/graph", response_model=GraphData)
async def full_graph(
    max_nodes: int = Query(500, ge=1, le=2000),
    user: User = Depends(get_current_user),
    graph: KnowledgeGraph = Depends(get_knowledge_graph),
) -> GraphData:
    """The user's whole knowledge graph (most-mentioned entities first)."""
    return await graph.get_full_graph(user_id=user.id, max_nodes=max_nodes)


@router.get("/entities/{name}", response_model=EntityDetailResponse)
async def entity_detail(
    name: str,
    user: User = Depends(get_current_user),
    memory: KnowledgeMemory = Depends(get_knowledge_memory),
    graph: KnowledgeGraph = Depends(get_knowledge_graph),
) -> EntityDetailResponse:
    """One entity, its 1-hop neighbourhood and its research timeline."""
    entity = await graph.find_entity(user_id=user.id, name=name)
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    neighbourhood = await graph.get_entity_graph(user_id=user.id, name=entity.name)
    timeline = await memory.get_timeline(user_id=user.id, name=entity.name)
    node = next(
        (
            n
            for n in (neighbourhood.nodes if neighbourhood else [])
            if n.id == str(entity.id)
        ),
        None,
    )
    if node is None or neighbourhood is None:  # deleted between reads
        raise HTTPException(status_code=404, detail="Entity not found")
    return EntityDetailResponse(
        entity=node, graph=neighbourhood, timeline=timeline or []
    )


@router.get("/connections", response_model=ConnectionsResponse)
async def connections(
    source: str = Query(..., alias="from", min_length=1, max_length=255),
    target: str = Query(..., alias="to", min_length=1, max_length=255),
    max_depth: int = Query(4, ge=1, le=6),
    limit: int = Query(5, ge=1, le=20),
    user: User = Depends(get_current_user),
    memory: KnowledgeMemory = Depends(get_knowledge_memory),
) -> ConnectionsResponse:
    """Shortest paths between two entities in the user's graph."""
    paths: Optional[list[ConnectionPath]] = await memory.find_connections(
        user_id=user.id,
        source=source,
        target=target,
        max_depth=max_depth,
        max_paths=limit,
    )
    if paths is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return ConnectionsResponse(paths=paths)
