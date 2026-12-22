"""Cross-session knowledge recall, connection paths and entity timelines.

``recall`` searches the chunks of a user's past research sessions (each
session has its own Chroma collection), boosts chunks that mention entities
from the user's knowledge graph, and decays older research:
``score *= exp(-0.01 * days_since_research)`` unless recency is off.
"""

from __future__ import annotations

import asyncio
import math
import re
from collections import deque
from datetime import datetime, timezone
from typing import Any, Optional, Protocol, Sequence
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (
    KnowledgeEntitySession,
    KnowledgeRelationship,
    ResearchSession,
    ResearchTurn,
)
from app.db.vector_store import RetrievedChunk, VectorStore
from app.knowledge.graph import GraphEdge, GraphNode, KnowledgeGraph
from app.observability import span, traced

DEFAULT_DECAY_PER_DAY = 0.01
DEFAULT_ENTITY_BOOST = 1.2
# Chunks less similar than this to the query are noise, not recall.
DEFAULT_MIN_SIMILARITY = 0.2
# Entities matched in the query must score at least this to boost chunks.
_MIN_ENTITY_MATCH = 0.5
# Upper bound on BFS work for connection paths in dense graphs.
_MAX_PATH_EXPANSIONS = 20_000


class _Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class RecallHit(BaseModel):
    chunk_id: str
    text: str
    source_url: str
    source_title: str
    source_name: str
    session_id: str
    session_name: str
    researched_at: str
    similarity: float
    score: float
    matched_entities: list[str] = Field(default_factory=list)


class ConnectionPath(BaseModel):
    length: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class TimelineEntry(BaseModel):
    session_id: str
    session_name: str
    turn_id: str
    query: str
    researched_at: str


def _utc(value: Optional[datetime]) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _mentions(text: str, terms: Sequence[str]) -> list[str]:
    """Which of *terms* appear in *text* as whole words (case-insensitive)."""
    lowered = text.lower()
    found = []
    for term in terms:
        if term in lowered and re.search(
            rf"(?<![\w]){re.escape(term)}(?![\w])", lowered
        ):
            found.append(term)
    return found


class KnowledgeMemory:
    """Reads across all of one user's research sessions."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        vector_store: Any,
        embedder: _Embedder,
        graph: Optional[KnowledgeGraph] = None,
        *,
        max_sessions: int = 50,
        decay_per_day: float = DEFAULT_DECAY_PER_DAY,
        entity_boost: float = DEFAULT_ENTITY_BOOST,
        min_similarity: float = DEFAULT_MIN_SIMILARITY,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._vector_store = vector_store
        self._embedder = embedder
        self._graph = graph or KnowledgeGraph(sessionmaker)
        self._max_sessions = max_sessions
        self._decay_per_day = decay_per_day
        self._entity_boost = entity_boost
        self._min_similarity = min_similarity

    # ------------------------------------------------------------------
    # Recall
    # ------------------------------------------------------------------

    async def recall(
        self,
        *,
        user_id: UUID,
        query: str,
        limit: int = 10,
        recency: bool = True,
    ) -> list[RecallHit]:
        """Past-session chunks relevant to *query*, best first."""
        text = (query or "").strip()
        if not text:
            return []

        sessions = await self._recent_sessions(user_id)
        existing = set(await asyncio.to_thread(self._vector_store.list_collections))
        targets = [
            (session, last_at)
            for session, last_at in sessions
            if VectorStore.collection_name_for_session(str(session.id)) in existing
        ]
        if not targets:
            return []

        with span("knowledge.recall", sessions=len(targets)) as step:
            [embedding] = await self._embedder.embed([text])
            matches = await self._graph.search_entities(
                user_id=user_id, query=text, limit=10
            )
            terms: list[str] = []
            for match in matches:
                if match.score < _MIN_ENTITY_MATCH:
                    continue
                for term in [match.entity.name, *match.entity.aliases]:
                    if len(term) >= 2 and term not in terms:
                        terms.append(term)

            results = await asyncio.to_thread(
                self._query_sessions,
                [str(session.id) for session, _ in targets],
                embedding,
                limit,
            )

            now = datetime.now(timezone.utc)
            best: dict[str, RecallHit] = {}
            for (session, last_at), found in zip(targets, results):
                researched = _utc(last_at or session.updated_at)
                days = max(0.0, (now - researched).total_seconds() / 86400)
                decay = math.exp(-self._decay_per_day * days) if recency else 1.0
                for rc in found:
                    if rc.score < self._min_similarity:
                        continue
                    matched = _mentions(rc.chunk.text, terms)
                    score = rc.score * decay
                    if matched:
                        score *= self._entity_boost
                    hit = best.get(rc.chunk.chunk_id)
                    if hit is not None and hit.score >= score:
                        continue
                    best[rc.chunk.chunk_id] = RecallHit(
                        chunk_id=rc.chunk.chunk_id,
                        text=rc.chunk.text,
                        source_url=rc.chunk.source_url,
                        source_title=rc.chunk.source_title,
                        source_name=rc.chunk.source_name,
                        session_id=str(session.id),
                        session_name=session.name,
                        researched_at=researched.isoformat(),
                        similarity=round(float(rc.score), 4),
                        score=round(score, 4),
                        matched_entities=matched,
                    )
            # The same passage can be stored under several chunk ids (e.g. one
            # abstract found by two sub-queries); keep its best-scoring copy.
            ranked: list[RecallHit] = []
            seen_text: set[str] = set()
            for hit in sorted(best.values(), key=lambda h: h.score, reverse=True):
                key = " ".join(hit.text.lower().split())
                if key in seen_text:
                    continue
                seen_text.add(key)
                ranked.append(hit)
            step.set_attr(candidates=len(best), boosted_terms=len(terms))
        return ranked[: max(1, limit)]

    def _query_sessions(
        self, session_ids: list[str], embedding: list[float], limit: int
    ) -> list[list[RetrievedChunk]]:
        # One thread, sequential: Chroma's local client is not shared
        # across threads here, and each query takes milliseconds.
        return [
            self._vector_store.query_session(sid, embedding, n_results=limit)
            for sid in session_ids
        ]

    async def _recent_sessions(
        self, user_id: UUID
    ) -> list[tuple[ResearchSession, Optional[datetime]]]:
        last_turn = (
            select(
                ResearchTurn.session_id.label("session_id"),
                func.max(ResearchTurn.created_at).label("last_at"),
            )
            .group_by(ResearchTurn.session_id)
            .subquery()
        )
        activity = func.coalesce(last_turn.c.last_at, ResearchSession.updated_at)
        stmt = (
            select(ResearchSession, last_turn.c.last_at)
            .outerjoin(last_turn, last_turn.c.session_id == ResearchSession.id)
            .where(
                ResearchSession.user_id == user_id,
                ResearchSession.archived_at.is_(None),
            )
            .order_by(activity.desc())
            .limit(self._max_sessions)
        )
        async with self._sessionmaker() as db:
            return [(row[0], row[1]) for row in (await db.execute(stmt)).all()]

    # ------------------------------------------------------------------
    # Connections
    # ------------------------------------------------------------------

    @traced(
        "graph.find_connections", inputs=("source", "target", "max_depth"), output=False
    )
    async def find_connections(
        self,
        *,
        user_id: UUID,
        source: str,
        target: str,
        max_depth: int = 4,
        max_paths: int = 5,
    ) -> Optional[list[ConnectionPath]]:
        """Shortest paths between two entities (edges in either direction).

        Returns ``None`` when either entity is unknown, ``[]`` when they are
        not connected within *max_depth* hops.
        """
        start = await self._graph.find_entity(user_id=user_id, name=source)
        goal = await self._graph.find_entity(user_id=user_id, name=target)
        if start is None or goal is None:
            return None
        if start.id == goal.id:
            nodes = await self._graph.load_nodes(user_id=user_id, ids=[start.id])
            return [ConnectionPath(length=0, nodes=list(nodes.values()), edges=[])]

        neighbours: dict[UUID, list[tuple[UUID, KnowledgeRelationship]]] = {}
        for rel in await self._graph.list_relationships(user_id=user_id):
            neighbours.setdefault(rel.source_entity_id, []).append(
                (rel.target_entity_id, rel)
            )
            neighbours.setdefault(rel.target_entity_id, []).append(
                (rel.source_entity_id, rel)
            )

        found: list[tuple[list[UUID], list[KnowledgeRelationship]]] = []
        seen_routes: set[tuple[UUID, ...]] = set()
        queue: deque[tuple[list[UUID], list[KnowledgeRelationship]]] = deque(
            [([start.id], [])]
        )
        expansions = 0
        while queue and len(found) < max_paths and expansions < _MAX_PATH_EXPANSIONS:
            path, rels = queue.popleft()
            if len(rels) >= max_depth:
                continue
            for neighbour, rel in neighbours.get(path[-1], []):
                expansions += 1
                if neighbour in path:
                    continue
                route = (*path, neighbour)
                if neighbour == goal.id:
                    # Several relationships can join the same two entities;
                    # one path per sequence of entities.
                    if route not in seen_routes:
                        seen_routes.add(route)
                        found.append((list(route), [*rels, rel]))
                    continue
                queue.append((list(route), [*rels, rel]))

        ids = {entity_id for route, _ in found for entity_id in route}
        nodes = await self._graph.load_nodes(user_id=user_id, ids=ids)
        return [
            ConnectionPath(
                length=len(rels),
                nodes=[nodes[i] for i in route if i in nodes],
                edges=[
                    GraphEdge(
                        id=f"{r.source_entity_id}:{r.type}:{r.target_entity_id}",
                        source_id=str(r.source_entity_id),
                        target_id=str(r.target_entity_id),
                        type=r.type,
                        confidence=float(r.confidence),
                        context=r.context or "",
                    )
                    for r in rels
                ],
            )
            for route, rels in found
        ]

    # ------------------------------------------------------------------
    # Timeline
    # ------------------------------------------------------------------

    @traced("graph.timeline", inputs=("name",), output=False)
    async def get_timeline(
        self, *, user_id: UUID, name: str
    ) -> Optional[list[TimelineEntry]]:
        """Research turns about an entity, oldest first (``None`` if unknown).

        Within each session that mentioned the entity, turns whose query or
        answer names it are listed; otherwise the session's first turn.
        """
        entity = await self._graph.find_entity(user_id=user_id, name=name)
        if entity is None:
            return None
        terms = [entity.name, *(entity.aliases or [])]

        stmt = (
            select(ResearchTurn, ResearchSession)
            .join(ResearchSession, ResearchTurn.session_id == ResearchSession.id)
            .join(
                KnowledgeEntitySession,
                KnowledgeEntitySession.session_id == ResearchSession.id,
            )
            .where(
                KnowledgeEntitySession.entity_id == entity.id,
                ResearchSession.user_id == user_id,
            )
            .order_by(ResearchTurn.created_at)
        )
        async with self._sessionmaker() as db:
            rows = (await db.execute(stmt)).all()

        by_session: dict[UUID, list[tuple[ResearchTurn, ResearchSession]]] = {}
        for turn, session in rows:
            by_session.setdefault(session.id, []).append((turn, session))

        picked: list[tuple[ResearchTurn, ResearchSession]] = []
        for turns in by_session.values():
            relevant = [
                (t, s) for t, s in turns if _mentions(f"{t.query}\n{t.answer}", terms)
            ]
            picked.extend(relevant or turns[:1])
        picked.sort(key=lambda pair: _utc(pair[0].created_at))
        return [
            TimelineEntry(
                session_id=str(session.id),
                session_name=session.name,
                turn_id=str(turn.id),
                query=turn.query,
                researched_at=_utc(turn.created_at).isoformat(),
            )
            for turn, session in picked
        ]
