"""Turns a finished research answer into knowledge-graph updates."""

from __future__ import annotations

import logging
from typing import Any, Protocol
from uuid import UUID

from app.knowledge.entities import ExtractionResult
from app.knowledge.graph import KnowledgeGraph
from app.observability import set_summary, span

logger = logging.getLogger(__name__)


class _Extractor(Protocol):
    async def extract(self, *, query: str, answer: str) -> ExtractionResult: ...


class KnowledgeUpdater:
    """extract → add_entities → add_relationships for one research turn."""

    def __init__(self, extractor: _Extractor, graph: KnowledgeGraph) -> None:
        self._extractor = extractor
        self._graph = graph

    async def process_turn(
        self,
        *,
        user_id: UUID | str,
        session_id: UUID | str,
        query: str,
        answer: str,
    ) -> dict[str, Any]:
        uid = user_id if isinstance(user_id, UUID) else UUID(str(user_id))
        sid = session_id if isinstance(session_id, UUID) else UUID(str(session_id))

        extraction = await self._extractor.extract(query=query, answer=answer)
        if extraction.is_empty:
            set_summary(entities=0, relationships=0)
            return {"entities": 0, "relationships": 0}

        with span("knowledge.store", entities=len(extraction.entities)) as step:
            resolved = await self._graph.add_entities(
                user_id=uid, session_id=sid, entities=extraction.entities
            )
            added = await self._graph.add_relationships(
                user_id=uid,
                session_id=sid,
                relationships=extraction.relationships,
                resolved=resolved,
            )
            step.set_attr(relationships=added)

        set_summary(entities=len(extraction.entities), relationships=added)
        logger.info(
            "knowledge updated session=%s entities=%d relationships=%d",
            sid,
            len(extraction.entities),
            added,
        )
        return {"entities": len(extraction.entities), "relationships": added}
