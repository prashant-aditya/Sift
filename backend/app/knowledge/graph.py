"""Per-user knowledge graph stored in SQL (SQLite in dev, PostgreSQL in prod).

Entities are unique per ``(user_id, name)``; re-encountering one increments
``mention_count`` and moves ``last_seen``.  Relationships are recorded per
research session and aggregated (max confidence) when a graph is read.

Graph payloads match the frontend's ``GraphData`` type
(``frontend/src/types/knowledge.ts``), plus ``aliases`` and ``session_ids``
on nodes.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Iterable, Optional, Sequence
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import String, cast, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import KnowledgeEntity, KnowledgeEntitySession, KnowledgeRelationship
from app.knowledge.entities import (
    DEFAULT_ENTITY_TYPE,
    MAX_ALIASES,
    Entity,
    Relationship,
    normalize_name,
)
from app.observability import traced

logger = logging.getLogger(__name__)

# Words that never identify an entity on their own when searching by token.
_STOPWORDS = frozenset(
    "a an and are as at be between by compare comparison difference does for from "
    "how in into is it its of on or over than that the their this to use used using "
    "versus vs what when where which who why with".split()
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Optional[datetime]) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:  # SQLite drops the offset; values are stored as UTC.
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


class GraphNode(BaseModel):
    id: str
    name: str
    type: str
    description: str = ""
    mention_count: int
    first_seen: str
    last_seen: str
    aliases: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)


class GraphEdge(BaseModel):
    id: str
    source_id: str
    target_id: str
    type: str
    confidence: float
    context: str = ""


class GraphData(BaseModel):
    nodes: list[GraphNode] = Field(default_factory=list)
    edges: list[GraphEdge] = Field(default_factory=list)


class EntityMatch(BaseModel):
    entity: GraphNode
    score: float


def _merge_aliases(existing: Sequence[str], new: Iterable[str], name: str) -> list[str]:
    merged = [a for a in existing if a and a != name]
    for alias in new:
        if alias and alias != name and alias not in merged:
            merged.append(alias)
    return merged[:MAX_ALIASES]


def _alias_pattern(term: str) -> str:
    """JSON-encoded alias as it appears inside the stored ``aliases`` text."""
    return '"' + term.replace("\\", "\\\\").replace('"', '\\"') + '"'


class KnowledgeGraph:
    """Reads and writes one user's knowledge graph."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    @traced("graph.add_entities", inputs=(), output=False)
    async def add_entities(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        entities: Sequence[Entity],
    ) -> dict[str, UUID]:
        """Upsert *entities* and link them to *session_id*.

        Returns every spelling seen (each entity's name and aliases) mapped
        to the stored entity id, for resolving relationships.
        """
        if not entities:
            return {}
        try:
            return await self._add_entities_once(user_id, session_id, entities)
        except IntegrityError:
            # Another worker inserted one of these names concurrently; the
            # retry sees its row and merges into it.
            logger.info("knowledge entity insert raced; retrying once")
            return await self._add_entities_once(user_id, session_id, entities)

    async def _add_entities_once(
        self, user_id: UUID, session_id: UUID, entities: Sequence[Entity]
    ) -> dict[str, UUID]:
        now = _utcnow()
        terms: set[str] = set()
        for ent in entities:
            terms.add(ent.name)
            terms.update(ent.aliases)

        async with self._sessionmaker() as db:
            existing = await self._load_matching(db, user_id, terms)
            by_name = {e.name: e for e in existing}
            by_alias: dict[str, KnowledgeEntity] = {}
            for row in existing:
                for alias in row.aliases or []:
                    by_alias.setdefault(alias, row)

            linked = set(
                (
                    await db.execute(
                        select(KnowledgeEntitySession.entity_id).where(
                            KnowledgeEntitySession.session_id == session_id,
                            KnowledgeEntitySession.entity_id.in_(
                                [e.id for e in existing]
                            ),
                        )
                    )
                ).scalars()
            )

            resolved: dict[str, UUID] = {}
            touched: set[UUID] = set()
            for ent in entities:
                row = (
                    by_name.get(ent.name)
                    or by_alias.get(ent.name)
                    or next((by_name[a] for a in ent.aliases if a in by_name), None)
                )
                if row is None:
                    row = KnowledgeEntity(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        name=ent.name,
                        type=ent.type,
                        description=ent.description,
                        aliases=list(ent.aliases[:MAX_ALIASES]),
                        mention_count=1,
                        first_seen=now,
                        last_seen=now,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(row)
                    by_name[row.name] = row
                    touched.add(row.id)
                else:
                    if row.id not in touched:
                        row.mention_count = (row.mention_count or 0) + 1
                        row.last_seen = now
                        touched.add(row.id)
                    if row.type == DEFAULT_ENTITY_TYPE and ent.type != row.type:
                        row.type = ent.type
                    if len(ent.description) > len(row.description or ""):
                        row.description = ent.description
                    spellings = [ent.name, *ent.aliases]
                    aliases = _merge_aliases(row.aliases or [], spellings, row.name)
                    if aliases != list(row.aliases or []):
                        row.aliases = aliases
                for alias in row.aliases or []:
                    by_alias.setdefault(alias, row)

                if row.id not in linked:
                    db.add(
                        KnowledgeEntitySession(
                            entity_id=row.id, session_id=session_id, created_at=now
                        )
                    )
                    linked.add(row.id)

                resolved[ent.name] = row.id
                for alias in ent.aliases:
                    resolved.setdefault(alias, row.id)

            await db.commit()
            return resolved

    @traced("graph.add_relationships", inputs=(), output=False)
    async def add_relationships(
        self,
        *,
        user_id: UUID,
        session_id: UUID,
        relationships: Sequence[Relationship],
        resolved: Optional[dict[str, UUID]] = None,
    ) -> int:
        """Store *relationships* for *session_id*; returns how many were added.

        Names are resolved through *resolved* (from ``add_entities``), then
        the user's stored entities.  Unknown names and duplicates within the
        session are skipped.
        """
        if not relationships:
            return 0
        names = dict(resolved or {})
        missing = {
            n for r in relationships for n in (r.source, r.target) if n not in names
        }

        async with self._sessionmaker() as db:
            if missing:
                for row in await self._load_matching(db, user_id, missing):
                    names.setdefault(row.name, row.id)
                    for alias in row.aliases or []:
                        names.setdefault(alias, row.id)

            existing = {
                (r.source_entity_id, r.target_entity_id, r.type)
                for r in (
                    await db.execute(
                        select(KnowledgeRelationship).where(
                            KnowledgeRelationship.user_id == user_id,
                            KnowledgeRelationship.session_id == session_id,
                        )
                    )
                ).scalars()
            }

            added = 0
            now = _utcnow()
            for rel in relationships:
                source_id, target_id = names.get(rel.source), names.get(rel.target)
                if source_id is None or target_id is None or source_id == target_id:
                    continue
                key = (source_id, target_id, rel.type)
                if key in existing:
                    continue
                existing.add(key)
                db.add(
                    KnowledgeRelationship(
                        id=uuid.uuid4(),
                        user_id=user_id,
                        source_entity_id=source_id,
                        target_entity_id=target_id,
                        type=rel.type,
                        context=rel.context,
                        session_id=session_id,
                        confidence=rel.confidence,
                        created_at=now,
                        updated_at=now,
                    )
                )
                added += 1
            await db.commit()
            return added

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    async def find_entity(
        self, *, user_id: UUID, name: str
    ) -> Optional[KnowledgeEntity]:
        """The entity called *name* (or with *name* as an alias), if any."""
        term = normalize_name(name)
        if not term:
            return None
        async with self._sessionmaker() as db:
            rows = await self._load_matching(db, user_id, {term})
        for row in rows:
            if row.name == term:
                return row
        return next((r for r in rows if term in (r.aliases or [])), None)

    @traced("graph.entity", inputs=("name",), output=False)
    async def get_entity_graph(
        self, *, user_id: UUID, name: str
    ) -> Optional[GraphData]:
        """The entity plus its 1-hop neighbourhood, or ``None`` if unknown."""
        center = await self.find_entity(user_id=user_id, name=name)
        if center is None:
            return None
        async with self._sessionmaker() as db:
            rels = list(
                (
                    await db.execute(
                        select(KnowledgeRelationship).where(
                            KnowledgeRelationship.user_id == user_id,
                            or_(
                                KnowledgeRelationship.source_entity_id == center.id,
                                KnowledgeRelationship.target_entity_id == center.id,
                            ),
                        )
                    )
                ).scalars()
            )
            ids = {center.id}
            for rel in rels:
                ids.update((rel.source_entity_id, rel.target_entity_id))
            nodes = await self._load_entities(db, user_id, ids)
            return await self._build_graph(db, nodes, rels)

    @traced("graph.session", inputs=("session_id",), output=False)
    async def get_session_graph(self, *, user_id: UUID, session_id: UUID) -> GraphData:
        """Entities and relationships recorded for one research session."""
        async with self._sessionmaker() as db:
            entity_ids = set(
                (
                    await db.execute(
                        select(KnowledgeEntitySession.entity_id).where(
                            KnowledgeEntitySession.session_id == session_id
                        )
                    )
                ).scalars()
            )
            rels = list(
                (
                    await db.execute(
                        select(KnowledgeRelationship).where(
                            KnowledgeRelationship.user_id == user_id,
                            KnowledgeRelationship.session_id == session_id,
                        )
                    )
                ).scalars()
            )
            for rel in rels:
                entity_ids.update((rel.source_entity_id, rel.target_entity_id))
            nodes = await self._load_entities(db, user_id, entity_ids)
            return await self._build_graph(db, nodes, rels)

    @traced("graph.full", inputs=("max_nodes",), output=False)
    async def get_full_graph(self, *, user_id: UUID, max_nodes: int = 500) -> GraphData:
        """The user's graph: the *max_nodes* most-mentioned entities and the
        edges between them."""
        async with self._sessionmaker() as db:
            nodes = list(
                (
                    await db.execute(
                        select(KnowledgeEntity)
                        .where(KnowledgeEntity.user_id == user_id)
                        .order_by(
                            KnowledgeEntity.mention_count.desc(),
                            KnowledgeEntity.last_seen.desc(),
                        )
                        .limit(max(1, max_nodes))
                    )
                ).scalars()
            )
            ids = [n.id for n in nodes]
            rels = (
                list(
                    (
                        await db.execute(
                            select(KnowledgeRelationship).where(
                                KnowledgeRelationship.user_id == user_id,
                                KnowledgeRelationship.source_entity_id.in_(ids),
                                KnowledgeRelationship.target_entity_id.in_(ids),
                            )
                        )
                    ).scalars()
                )
                if ids
                else []
            )
            return await self._build_graph(db, nodes, rels)

    @traced("graph.search", inputs=("query", "limit"), output=False)
    async def search_entities(
        self, *, user_id: UUID, query: str, limit: int = 10
    ) -> list[EntityMatch]:
        """Entities matching *query* by name, alias or description, best first.

        Whole-query matches outrank matches on single words of the query, so
        ``"kafka vs rabbitmq"`` finds both ``kafka`` and ``rabbitmq``.
        """
        full = normalize_name(query)
        if not full:
            return []
        tokens = [
            t
            for t in (normalize_name(w) for w in full.split(" "))
            if len(t) >= 2 and t not in _STOPWORDS and t != full
        ]
        terms = [full, *dict.fromkeys(tokens)]

        aliases_text = cast(KnowledgeEntity.aliases, String)
        conditions: list[Any] = [
            KnowledgeEntity.description.ilike(f"%{_escape_like(full)}%", escape="\\")
        ]
        for term in terms:
            conditions.append(KnowledgeEntity.name.contains(term, autoescape=True))
            conditions.append(aliases_text.contains(term, autoescape=True))

        async with self._sessionmaker() as db:
            rows = list(
                (
                    await db.execute(
                        select(KnowledgeEntity)
                        .where(KnowledgeEntity.user_id == user_id, or_(*conditions))
                        .limit(500)
                    )
                ).scalars()
            )

            scored: list[tuple[float, KnowledgeEntity]] = []
            for row in rows:
                score = 0.0
                for weight, term in [(1.0, full)] + [(0.8, t) for t in terms[1:]]:
                    score = max(score, weight * _term_score(row, term))
                if score == 0.0 and full in (row.description or "").lower():
                    score = 0.3
                if score > 0.0:
                    # Small tie-breaker for well-known entities.
                    score += min(row.mention_count or 0, 50) / 1000
                    scored.append((round(score, 4), row))
            scored.sort(key=lambda pair: (-pair[0], pair[1].name))
            top = scored[: max(1, limit)]
            nodes = await self._to_nodes(db, [row for _, row in top])
        return [
            EntityMatch(entity=node, score=score)
            for node, (score, _) in zip(nodes, top)
        ]

    async def load_nodes(
        self, *, user_id: UUID, ids: Iterable[UUID]
    ) -> dict[UUID, GraphNode]:
        """Graph nodes for the given entity ids (unknown ids are skipped)."""
        async with self._sessionmaker() as db:
            rows = await self._load_entities(db, user_id, ids)
            nodes = await self._to_nodes(db, rows)
        return {UUID(n.id): n for n in nodes}

    async def list_relationships(self, *, user_id: UUID) -> list[KnowledgeRelationship]:
        """Every relationship row in the user's graph (all sessions)."""
        async with self._sessionmaker() as db:
            return list(
                (
                    await db.execute(
                        select(KnowledgeRelationship).where(
                            KnowledgeRelationship.user_id == user_id
                        )
                    )
                ).scalars()
            )

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _load_matching(
        db: AsyncSession, user_id: UUID, terms: Iterable[str]
    ) -> list[KnowledgeEntity]:
        """Entities whose name, or one of whose aliases, is one of *terms*."""
        wanted = sorted({t for t in terms if t})
        if not wanted:
            return []
        aliases_text = cast(KnowledgeEntity.aliases, String)
        conditions: list[Any] = [KnowledgeEntity.name.in_(wanted)]
        conditions.extend(
            aliases_text.contains(_alias_pattern(t), autoescape=True) for t in wanted
        )
        rows = (
            await db.execute(
                select(KnowledgeEntity).where(
                    KnowledgeEntity.user_id == user_id, or_(*conditions)
                )
            )
        ).scalars()
        wanted_set = set(wanted)
        # LIKE on JSON text is a prefilter; confirm exact alias matches here.
        return [
            r
            for r in rows
            if r.name in wanted_set or wanted_set.intersection(r.aliases or [])
        ]

    @staticmethod
    async def _load_entities(
        db: AsyncSession, user_id: UUID, ids: Iterable[UUID]
    ) -> list[KnowledgeEntity]:
        id_list = list(ids)
        if not id_list:
            return []
        return list(
            (
                await db.execute(
                    select(KnowledgeEntity).where(
                        KnowledgeEntity.user_id == user_id,
                        KnowledgeEntity.id.in_(id_list),
                    )
                )
            ).scalars()
        )

    @staticmethod
    async def _session_ids(
        db: AsyncSession, entity_ids: Sequence[UUID]
    ) -> dict[UUID, list[str]]:
        out: dict[UUID, list[str]] = {}
        if not entity_ids:
            return out
        rows = await db.execute(
            select(KnowledgeEntitySession.entity_id, KnowledgeEntitySession.session_id)
            .where(KnowledgeEntitySession.entity_id.in_(list(entity_ids)))
            .order_by(KnowledgeEntitySession.created_at)
        )
        for entity_id, session_id in rows:
            out.setdefault(entity_id, []).append(str(session_id))
        return out

    async def _to_nodes(
        self, db: AsyncSession, rows: Sequence[KnowledgeEntity]
    ) -> list[GraphNode]:
        sessions = await self._session_ids(db, [r.id for r in rows])
        return [
            GraphNode(
                id=str(r.id),
                name=r.name,
                type=r.type,
                description=r.description or "",
                mention_count=r.mention_count or 0,
                first_seen=_iso(r.first_seen),
                last_seen=_iso(r.last_seen),
                aliases=list(r.aliases or []),
                session_ids=sessions.get(r.id, []),
            )
            for r in rows
        ]

    async def _build_graph(
        self,
        db: AsyncSession,
        nodes: Sequence[KnowledgeEntity],
        rels: Sequence[KnowledgeRelationship],
    ) -> GraphData:
        node_ids = {n.id for n in nodes}
        edges: dict[tuple[UUID, UUID, str], GraphEdge] = {}
        for rel in rels:
            if (
                rel.source_entity_id not in node_ids
                or rel.target_entity_id not in node_ids
            ):
                continue
            key = (rel.source_entity_id, rel.target_entity_id, rel.type)
            edge = edges.get(key)
            if edge is None:
                edges[key] = GraphEdge(
                    id=f"{rel.source_entity_id}:{rel.type}:{rel.target_entity_id}",
                    source_id=str(rel.source_entity_id),
                    target_id=str(rel.target_entity_id),
                    type=rel.type,
                    confidence=float(rel.confidence),
                    context=rel.context or "",
                )
            elif rel.confidence > edge.confidence:
                edge.confidence = float(rel.confidence)
                edge.context = rel.context or edge.context
        ordered = sorted(nodes, key=lambda n: (-(n.mention_count or 0), n.name))
        return GraphData(
            nodes=await self._to_nodes(db, ordered), edges=list(edges.values())
        )


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _term_score(row: KnowledgeEntity, term: str) -> float:
    """How well *term* matches the entity's name or aliases (0 = no match)."""
    name = row.name
    aliases = row.aliases or []
    if name == term:
        return 1.0
    if term in aliases:
        return 0.95
    if name.startswith(term):
        return 0.8
    if term in name:
        return 0.6
    if any(term in alias for alias in aliases):
        return 0.5
    return 0.0
