"""LLM-based entity and relationship extraction for the knowledge graph.

``EntityExtractor`` asks the LLM for a JSON graph of a research answer;
``normalize_extraction`` turns whatever came back into clean, deduplicated
``Entity`` / ``Relationship`` models.  Names are normalized (lowercase,
trimmed, known aliases resolved) so the same thing maps to one node across
sessions.
"""

from __future__ import annotations

import re
from typing import Any, Optional, Protocol

from pydantic import BaseModel, Field

from app.core.prompts import (
    ENTITY_EXTRACTION_SYSTEM_PROMPT,
    ENTITY_EXTRACTION_USER_TEMPLATE,
)
from app.observability import span

ENTITY_TYPES: frozenset[str] = frozenset(
    {
        "technology",
        "concept",
        "organization",
        "person",
        "protocol",
        "algorithm",
        "library",
        "service",
        "pattern",
    }
)
DEFAULT_ENTITY_TYPE = "concept"

RELATIONSHIP_TYPES: frozenset[str] = frozenset(
    {
        "compared_with",
        "depends_on",
        "implements",
        "alternative_to",
        "part_of",
        "used_by",
        "supersedes",
        "extends",
        "conflicts_with",
    }
)

# Well-known alternate names → canonical (already lowercased) name.  The LLM
# also returns per-entity aliases; those are stored on the entity and matched
# when later sessions mention them.
ALIASES: dict[str, str] = {
    "apache kafka": "kafka",
    "k8s": "kubernetes",
    "kube": "kubernetes",
    "postgres": "postgresql",
    "psql": "postgresql",
    "mongo": "mongodb",
    "elastic search": "elasticsearch",
    "golang": "go",
    "js": "javascript",
    "ecmascript": "javascript",
    "ts": "typescript",
    "nodejs": "node.js",
    "node": "node.js",
    "reactjs": "react",
    "react.js": "react",
    "vuejs": "vue",
    "vue.js": "vue",
    "apache spark": "spark",
    "apache airflow": "airflow",
    "apache cassandra": "cassandra",
    "rabbit mq": "rabbitmq",
    "aws": "amazon web services",
    "gcp": "google cloud platform",
    "llm": "large language model",
    "llms": "large language model",
    "large language models": "large language model",
    "rag": "retrieval-augmented generation",
    "retrieval augmented generation": "retrieval-augmented generation",
    "ml": "machine learning",
    "gen ai": "generative ai",
    "genai": "generative ai",
}

MAX_ENTITIES = 25
MAX_RELATIONSHIPS = 40
MAX_NAME_CHARS = 120
MAX_DESCRIPTION_CHARS = 500
MAX_CONTEXT_CHARS = 300
MAX_ALIASES = 10

_WS_RE = re.compile(r"\s+")
_EDGE_CHARS = " \t\r\n\"'`*_.,;:()[]{}"


class Entity(BaseModel):
    name: str
    type: str = DEFAULT_ENTITY_TYPE
    description: str = ""
    aliases: list[str] = Field(default_factory=list)


class Relationship(BaseModel):
    source: str
    target: str
    type: str
    context: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class ExtractionResult(BaseModel):
    entities: list[Entity] = Field(default_factory=list)
    relationships: list[Relationship] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not self.entities


def _clean(raw: str) -> str:
    """Lowercase, trim surrounding punctuation, collapse whitespace."""
    return _WS_RE.sub(" ", raw).strip(_EDGE_CHARS).lower()[:MAX_NAME_CHARS]


def normalize_name(raw: Any) -> str:
    """Canonical form of an entity name: ``"Apache Kafka "`` → ``"kafka"``.

    Returns ``""`` for anything that is not a usable name.
    """
    if not isinstance(raw, str):
        return ""
    cleaned = _clean(raw)
    return ALIASES.get(cleaned, cleaned)


def _as_str(value: Any, limit: int) -> str:
    return _WS_RE.sub(" ", value).strip()[:limit] if isinstance(value, str) else ""


def _as_confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 1.0
    if number != number:  # NaN
        return 1.0
    return min(1.0, max(0.0, number))


def _relationship_type(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return _WS_RE.sub("_", value.strip().lower()).replace("-", "_")


def normalize_extraction(raw: Optional[dict[str, Any]]) -> ExtractionResult:
    """Validate and normalize the LLM's JSON into an ``ExtractionResult``.

    - names normalized and aliases resolved; the original spelling is kept
      as an alias when it differs (``"Apache Kafka"`` → ``kafka`` + alias)
    - unknown entity types become ``concept``
    - duplicate entities are merged (aliases unioned, longest description)
    - relationships must join two extracted entities with a known type;
      self-loops and duplicates are dropped
    """
    if not isinstance(raw, dict):
        return ExtractionResult()

    merged: dict[str, Entity] = {}
    # Every spelling seen (name or alias) → canonical entity name.
    lookup: dict[str, str] = {}

    raw_entities = raw.get("entities")
    for item in raw_entities if isinstance(raw_entities, list) else []:
        if not isinstance(item, dict):
            continue
        original = item.get("name")
        name = normalize_name(original)
        if not name:
            continue
        # An entity whose name is another entity's alias merges into it.
        name = lookup.get(name, name)

        etype = item.get("type")
        etype = etype.strip().lower() if isinstance(etype, str) else ""
        if etype not in ENTITY_TYPES:
            etype = DEFAULT_ENTITY_TYPE

        aliases: list[str] = []
        spellings = [original]
        raw_aliases = item.get("aliases")
        if isinstance(raw_aliases, list):
            spellings.extend(raw_aliases)
        for spelling in spellings:
            if not isinstance(spelling, str):
                continue
            for form in {_clean(spelling), normalize_name(spelling)}:
                if form and form != name and form not in aliases:
                    aliases.append(form)

        description = _as_str(item.get("description"), MAX_DESCRIPTION_CHARS)

        existing = merged.get(name)
        if existing is None:
            if len(merged) >= MAX_ENTITIES:
                continue
            existing = Entity(name=name, type=etype, description=description)
            merged[name] = existing
        else:
            if existing.type == DEFAULT_ENTITY_TYPE and etype != DEFAULT_ENTITY_TYPE:
                existing.type = etype
            if len(description) > len(existing.description):
                existing.description = description
        for alias in aliases:
            if alias not in existing.aliases and len(existing.aliases) < MAX_ALIASES:
                existing.aliases.append(alias)

        lookup[name] = name
        for alias in existing.aliases:
            lookup.setdefault(alias, name)

    relationships: list[Relationship] = []
    seen_edges: set[tuple[str, str, str]] = set()
    raw_relationships = raw.get("relationships")
    for item in raw_relationships if isinstance(raw_relationships, list) else []:
        if not isinstance(item, dict) or len(relationships) >= MAX_RELATIONSHIPS:
            continue
        source = lookup.get(normalize_name(item.get("source")), "")
        target = lookup.get(normalize_name(item.get("target")), "")
        rtype = _relationship_type(item.get("type"))
        if not source or not target or source == target:
            continue
        if rtype not in RELATIONSHIP_TYPES:
            continue
        key = (source, target, rtype)
        if key in seen_edges:
            continue
        seen_edges.add(key)
        relationships.append(
            Relationship(
                source=source,
                target=target,
                type=rtype,
                context=_as_str(item.get("context"), MAX_CONTEXT_CHARS),
                confidence=_as_confidence(item.get("confidence")),
            )
        )

    return ExtractionResult(entities=list(merged.values()), relationships=relationships)


class _JSONGenerator(Protocol):
    async def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = ...,
        max_tokens: int = ...,
    ) -> Optional[dict[str, Any]]: ...


class EntityExtractor:
    """Extracts entities and relationships from a synthesized answer.

    Malformed model output yields an empty result; provider/API errors
    propagate so the calling task can retry.
    """

    def __init__(
        self,
        llm: Optional[_JSONGenerator] = None,
        *,
        max_answer_chars: int = 8000,
    ) -> None:
        if llm is None:
            from app.core.llm import LLMClient

            llm = LLMClient()
        self._llm = llm
        self._max_answer_chars = max_answer_chars

    async def extract(self, *, query: str, answer: str) -> ExtractionResult:
        text = (answer or "").strip()
        if not text:
            return ExtractionResult()

        prompt = ENTITY_EXTRACTION_USER_TEMPLATE.format(
            query=(query or "").strip(), answer=text[: self._max_answer_chars]
        )
        with span("knowledge.extract", answer_chars=len(text)) as step:
            raw = await self._llm.generate_json(
                system=ENTITY_EXTRACTION_SYSTEM_PROMPT,
                prompt=prompt,
                role="entity_extraction",
                temperature=0.1,
                # Reasoning models spend part of the budget before answering.
                max_tokens=4096,
            )
            result = normalize_extraction(raw)
            step.set_attr(
                parsed=raw is not None,
                entities=len(result.entities),
                relationships=len(result.relationships),
            )
        return result
