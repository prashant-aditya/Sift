"""Proactive research agent (Sprint 13, CP-4.6.1).

Looks through a user's knowledge graph for research worth doing next and
saves it as suggestions:

- **Knowledge gaps:** topics that keep coming up but are linked to at most
  one other topic.
- **Stale knowledge:** technologies last researched more than 30 days ago.
- **Incomplete comparisons:** two topics of the same kind, researched in
  separate sessions, that relate to the same thing but were never compared.
- **Trending:** the user's topics in this week's Hacker News front page (and
  r/programming when Reddit keys are set).

The detectors are plain rules over the graph, with no language-model calls,
so a weekly run over every user is cheap and never competes with live
research for the model's rate limit. Each idea has a ``dedupe_key``: once a
suggestion is run or dismissed it doesn't come back, and pending suggestions
whose reason no longer holds are expired.
"""

from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agents import trending
from app.agents.trending import TrendingItem
from app.db.models import (
    KnowledgeEntity,
    KnowledgeEntitySession,
    KnowledgeRelationship,
    ResearchSession,
    ResearchSuggestion,
)
from app.notifications import PROACTIVE_RESEARCH, add_notification
from app.observability import annotate, set_summary, traced

logger = logging.getLogger(__name__)

KNOWLEDGE_GAP = "knowledge_gap"
STALE_KNOWLEDGE = "stale_knowledge"
INCOMPLETE_COMPARISON = "incomplete_comparison"
TRENDING = "trending"
SUGGESTION_TYPES = (KNOWLEDGE_GAP, STALE_KNOWLEDGE, INCOMPLETE_COMPARISON, TRENDING)

PENDING = "pending"
EXECUTED = "executed"
DISMISSED = "dismissed"
EXPIRED = "expired"
SUGGESTION_STATUSES = (PENDING, EXECUTED, DISMISSED, EXPIRED)

PROACTIVE_TAG = "proactive"

STALE_AFTER_DAYS = 30
# A topic linked to at most this many others is a gap.
GAP_MAX_CONNECTIONS = 1
# Gaps, comparisons and trends only for topics that came up more than once.
MIN_MENTIONS = 2
# Users with research activity in this many days get the weekly analysis.
ACTIVE_DAYS = 30
# Pending trending suggestions are dropped after a week.
TRENDING_MAX_AGE_DAYS = 7
# Most entities considered for comparisons (by mentions), to bound the pairs.
MAX_COMPARISON_CANDIDATES = 150

# How many of each kind one run suggests, in the order they claim topics: a
# topic appears in at most one suggestion per run.
LIMITS: dict[str, int] = {
    TRENDING: 2,
    STALE_KNOWLEDGE: 3,
    INCOMPLETE_COMPARISON: 3,
    KNOWLEDGE_GAP: 3,
}

# Fast-moving kinds of entity, worth an update after a month.
STALE_TYPES = frozenset({"technology", "library", "service", "protocol"})
# Kinds compared with each other (type labels from extraction are loose, so
# tools are one group).
COMPARISON_GROUPS: dict[str, str] = {
    "technology": "tool",
    "library": "tool",
    "service": "tool",
    "protocol": "tool",
    "algorithm": "algorithm",
    "pattern": "pattern",
}
# Two topics are worth comparing when both stand in the same "peer" relation
# to a third: both alternatives to it (or compared with it), or both
# implementations of it. Sharing a part-of or depends-on link is not enough.
ALTERNATIVE = "alternative"
IMPLEMENTATION = "implementation"
_ALTERNATIVE_RELATIONS = frozenset({"alternative_to", "compared_with"})
_IMPLEMENTATION_RELATIONS = frozenset({"implements"})
TREND_TYPES = frozenset(
    {"technology", "library", "service", "protocol", "organization"}
)
# People and organizations aren't things to "explore how they work".
GAP_EXCLUDED_TYPES = frozenset({"person", "organization"})
# Names too common to say a headline is about the user's topic.
GENERIC_NAMES = frozenset(
    {
        "ai",
        "api",
        "apis",
        "app",
        "apps",
        "cache",
        "cloud",
        "code",
        "data",
        "database",
        "go",
        "llm",
        "llms",
        "memory",
        "model",
        "models",
        "network",
        "open source",
        "performance",
        "security",
        "server",
        "software",
        "storage",
        "web",
    }
)
MIN_TERM_CHARS = 3

TrendingFetcher = Callable[[], Awaitable[list[TrendingItem]]]


def _utc(dt: datetime) -> datetime:
    """SQLite returns naive datetimes; they are UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _date(dt: datetime) -> str:
    return f"{dt.day} {dt:%B %Y}"


def _quote(name: str) -> str:
    return f"\u201c{name}\u201d"


def _quoted_list(names: list[str]) -> str:
    quoted = [_quote(n) for n in names]
    if len(quoted) <= 1:
        return "".join(quoted)
    return ", ".join(quoted[:-1]) + " and " + quoted[-1]


def dedupe_key(kind: str, *parts: str) -> str:
    raw = ":".join([kind, *parts])
    if len(raw) <= 255:
        return raw
    return f"{kind}:{hashlib.sha1(raw.encode()).hexdigest()}"


@dataclass
class EntityInfo:
    """One entity with its links, as the detectors see it."""

    id: UUID
    name: str
    type: str
    aliases: list[str]
    mention_count: int
    last_seen: datetime
    neighbors: set[UUID] = field(default_factory=set)
    sessions: set[UUID] = field(default_factory=set)
    # Neighbour → how this entity is a peer to it (ALTERNATIVE, IMPLEMENTATION).
    peers: dict[UUID, set[str]] = field(default_factory=dict)


@dataclass
class SuggestionDraft:
    type: str
    title: str
    reasoning: str
    suggested_query: str
    dedupe_key: str
    entities: list[str]
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class Analysis:
    """One run's choices, plus what is needed to store them."""

    suggestions: list[SuggestionDraft]
    entity_count: int
    trending_items: int
    skipped_keys: set[str]


@traced("proactive.load_entities", inputs=(), output=False)
async def load_entities(db: AsyncSession, user_id: UUID) -> dict[UUID, EntityInfo]:
    """The user's entities with their neighbours and sessions."""
    rows = (
        (
            await db.execute(
                select(KnowledgeEntity).where(KnowledgeEntity.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )
    entities = {
        row.id: EntityInfo(
            id=row.id,
            name=row.name,
            type=row.type,
            aliases=[str(a) for a in (row.aliases or [])],
            mention_count=int(row.mention_count or 0),
            last_seen=_utc(row.last_seen),
        )
        for row in rows
    }
    edges = await db.execute(
        select(
            KnowledgeRelationship.source_entity_id,
            KnowledgeRelationship.target_entity_id,
            KnowledgeRelationship.type,
        ).where(KnowledgeRelationship.user_id == user_id)
    )
    for source, target, rtype in edges.all():
        if source == target or source not in entities or target not in entities:
            continue
        entities[source].neighbors.add(target)
        entities[target].neighbors.add(source)
        if rtype in _ALTERNATIVE_RELATIONS:
            entities[source].peers.setdefault(target, set()).add(ALTERNATIVE)
            entities[target].peers.setdefault(source, set()).add(ALTERNATIVE)
        elif rtype in _IMPLEMENTATION_RELATIONS:
            # "source implements target": the source is the implementation.
            entities[source].peers.setdefault(target, set()).add(IMPLEMENTATION)
    links = await db.execute(
        select(KnowledgeEntitySession.entity_id, KnowledgeEntitySession.session_id)
        .join(KnowledgeEntity, KnowledgeEntity.id == KnowledgeEntitySession.entity_id)
        .where(KnowledgeEntity.user_id == user_id)
    )
    for entity_id, session_id in links.all():
        if entity_id in entities:
            entities[entity_id].sessions.add(session_id)
    return entities


def _by_importance(entities: Iterable[EntityInfo]) -> list[EntityInfo]:
    return sorted(
        entities, key=lambda e: (-e.mention_count, -e.last_seen.timestamp(), e.name)
    )


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


class ProactiveResearchAgent:
    """Finds research worth suggesting in one user's knowledge graph."""

    def __init__(
        self,
        *,
        now: datetime | None = None,
        trending_fetcher: TrendingFetcher | None = None,
    ) -> None:
        self.now = _utc(now) if now is not None else datetime.now(timezone.utc)
        self._fetch_trending = trending_fetcher

    # -- detectors (each returns every candidate, most useful first) -------

    def find_knowledge_gaps(
        self, entities: dict[UUID, EntityInfo]
    ) -> list[SuggestionDraft]:
        drafts: list[SuggestionDraft] = []
        candidates = [
            e
            for e in entities.values()
            if e.type not in GAP_EXCLUDED_TYPES
            and e.mention_count >= MIN_MENTIONS
            and len(e.neighbors) <= GAP_MAX_CONNECTIONS
        ]
        for e in _by_importance(candidates):
            neighbor = next((entities[n] for n in e.neighbors if n in entities), None)
            if neighbor is None:
                linked = "nothing else"
                query = (
                    f"{e.name}: how does it work, what is it used for, "
                    "and what is it commonly used with?"
                )
            else:
                linked = f"only one other topic, {_quote(neighbor.name)}"
                query = (
                    f"{e.name}: how does it work, how does it relate to "
                    f"{neighbor.name}, and what else is it commonly used with?"
                )
            drafts.append(
                SuggestionDraft(
                    type=KNOWLEDGE_GAP,
                    title=f"Explore {e.name}",
                    reasoning=(
                        f"Your research mentions {_quote(e.name)} "
                        f"{_times(e.mention_count)}, but your knowledge graph links "
                        f"it to {linked}. Exploring it would connect it to what "
                        "you already know."
                    ),
                    suggested_query=query,
                    dedupe_key=dedupe_key(KNOWLEDGE_GAP, e.name),
                    entities=[e.name],
                    details={"connections": len(e.neighbors)},
                )
            )
        return drafts

    def find_stale_knowledge(
        self, entities: dict[UUID, EntityInfo]
    ) -> list[SuggestionDraft]:
        cutoff = self.now - timedelta(days=STALE_AFTER_DAYS)
        candidates = [
            e
            for e in entities.values()
            if e.type in STALE_TYPES and e.last_seen < cutoff
        ]
        drafts: list[SuggestionDraft] = []
        for e in _by_importance(candidates):
            days = (self.now - e.last_seen).days
            drafts.append(
                SuggestionDraft(
                    type=STALE_KNOWLEDGE,
                    title=f"Catch up on {e.name}",
                    reasoning=(
                        f"You last researched {_quote(e.name)} on "
                        f"{_date(e.last_seen)}, {days} days ago. Tools like this "
                        "change quickly: there may be new releases, deprecations "
                        "or better practices since."
                    ),
                    suggested_query=(
                        f"What has changed in {e.name} since {e.last_seen:%B %Y}? "
                        "Latest releases, notable changes and current best practices."
                    ),
                    # A later update makes it stale again a month on: new key.
                    dedupe_key=dedupe_key(
                        STALE_KNOWLEDGE, e.name, e.last_seen.date().isoformat()
                    ),
                    entities=[e.name],
                    details={
                        "last_researched": e.last_seen.isoformat(),
                        "days_since": days,
                    },
                )
            )
        return drafts

    def find_incomplete_comparisons(
        self, entities: dict[UUID, EntityInfo]
    ) -> list[SuggestionDraft]:
        candidates = _by_importance(
            e
            for e in entities.values()
            if e.type in COMPARISON_GROUPS
            and e.mention_count >= MIN_MENTIONS
            and e.sessions
            and e.peers
        )[:MAX_COMPARISON_CANDIDATES]
        scored: list[tuple[tuple[int, int, str], SuggestionDraft]] = []
        for i, a in enumerate(candidates):
            for b in candidates[i + 1 :]:
                if COMPARISON_GROUPS[a.type] != COMPARISON_GROUPS[b.type]:
                    continue
                # Researched together, or already linked: not "separately".
                if a.sessions & b.sessions or b.id in a.neighbors:
                    continue
                shared = [
                    entities[n]
                    for n in a.peers.keys() & b.peers.keys()
                    if a.peers[n] & b.peers[n]
                ]
                if not shared:
                    continue
                alternatives = [
                    n for n in shared if ALTERNATIVE in a.peers[n.id] & b.peers[n.id]
                ]
                group, relation = (
                    (alternatives, "come up as alternatives to")
                    if alternatives
                    else (shared, "implement")
                )
                common = [n.name for n in _by_importance(group)[:2]]
                first, second = sorted((a.name, b.name))
                draft = SuggestionDraft(
                    type=INCOMPLETE_COMPARISON,
                    title=f"Compare {a.name} and {b.name}",
                    reasoning=(
                        f"You researched {_quote(a.name)} and {_quote(b.name)} in "
                        f"separate sessions, and both {relation} "
                        f"{_quoted_list(common)}, but you haven't compared them "
                        "side by side."
                    ),
                    suggested_query=(
                        f"{a.name} vs {b.name}: how do they compare, "
                        "and when should you use each?"
                    ),
                    dedupe_key=dedupe_key(INCOMPLETE_COMPARISON, first, second),
                    entities=[a.name, b.name],
                    details={"shared": common},
                )
                score = (len(shared), a.mention_count + b.mention_count, first + second)
                scored.append((score, draft))
        scored.sort(key=lambda item: (-item[0][0], -item[0][1], item[0][2]))
        return [draft for _, draft in scored]

    def find_trending(
        self, entities: dict[UUID, EntityInfo], items: list[TrendingItem]
    ) -> list[SuggestionDraft]:
        if not items:
            return []
        candidates = [
            e
            for e in entities.values()
            if e.type in TREND_TYPES and e.mention_count >= MIN_MENTIONS
        ]
        found: list[tuple[EntityInfo, TrendingItem]] = []
        for e in candidates:
            terms = {
                t.strip().lower()
                for t in [e.name, *e.aliases]
                if len(t.strip()) >= MIN_TERM_CHARS
                and t.strip().lower() not in GENERIC_NAMES
            }
            if not terms:
                continue
            pattern = re.compile(
                r"(?<!\w)(?:"
                + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
                + r")(?!\w)",
                re.IGNORECASE,
            )
            matches = [item for item in items if pattern.search(item.title)]
            if matches:
                found.append((e, max(matches, key=lambda item: item.points)))
        found.sort(
            key=lambda pair: (-pair[0].mention_count, -pair[1].points, pair[0].name)
        )

        drafts: list[SuggestionDraft] = []
        for e, item in found:
            where = (
                "on the Hacker News front page"
                if item.source == "Hacker News"
                else f"among the hot posts on {item.source}"
            )
            points = f" ({item.points} points)" if item.points else ""
            drafts.append(
                SuggestionDraft(
                    type=TRENDING,
                    title=f"In the news: {e.name}",
                    reasoning=(
                        f"{_quote(item.title)} is {where}{points} and mentions "
                        f"{_quote(e.name)}, which comes up "
                        f"{_times(e.mention_count)} in your research."
                    ),
                    suggested_query=(
                        f"What's new with {e.name}? Recent discussion: {item.title}"
                    ),
                    dedupe_key=dedupe_key(
                        TRENDING,
                        e.name,
                        hashlib.sha1((item.url or item.title).encode()).hexdigest()[
                            :16
                        ],
                    ),
                    entities=[e.name],
                    details={
                        "story_title": item.title,
                        "story_url": item.url,
                        "story_source": item.source,
                    },
                )
            )
        return drafts

    # -- the run -----------------------------------------------------------

    async def _trending_items(self) -> list[TrendingItem]:
        fetch = self._fetch_trending or trending.fetch_trending
        try:
            return await fetch()
        except Exception:  # fail open
            logger.warning("Trending topics unavailable", exc_info=True)
            return []

    @traced("proactive.find_suggestions", inputs=(), output=False)
    async def analyze_knowledge_gaps(self, db: AsyncSession, user_id: UUID) -> Analysis:
        """Pick this run's suggestions for ``user_id`` (nothing is saved)."""
        entities = await load_entities(db, user_id)
        skipped = set(
            (
                await db.execute(
                    select(ResearchSuggestion.dedupe_key).where(
                        ResearchSuggestion.user_id == user_id,
                        ResearchSuggestion.status.in_((EXECUTED, DISMISSED)),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not entities:
            return Analysis([], 0, 0, skipped)

        items = await self._trending_items()
        candidates = {
            TRENDING: self.find_trending(entities, items),
            STALE_KNOWLEDGE: self.find_stale_knowledge(entities),
            INCOMPLETE_COMPARISON: self.find_incomplete_comparisons(entities),
            KNOWLEDGE_GAP: self.find_knowledge_gaps(entities),
        }
        annotate(
            entities=len(entities),
            trending_items=len(items),
            **{f"{kind}_found": len(drafts) for kind, drafts in candidates.items()},
        )
        chosen: list[SuggestionDraft] = []
        used: set[str] = set()
        for kind, limit in LIMITS.items():
            taken = 0
            for draft in candidates[kind]:
                if taken >= limit:
                    break
                if draft.dedupe_key in skipped or used.intersection(draft.entities):
                    continue
                chosen.append(draft)
                used.update(draft.entities)
                taken += 1
        annotate(suggested=len(chosen))
        return Analysis(chosen, len(entities), len(items), skipped)


@traced("proactive.store_suggestions", inputs=(), output=False)
async def store_suggestions(
    db: AsyncSession,
    user_id: UUID,
    analysis: Analysis,
    *,
    now: datetime,
) -> list[ResearchSuggestion]:
    """Save a run's suggestions; returns the ones that are new to the user.

    Pending suggestions found again are refreshed; ones no longer found are
    expired (trending ones only once they are a week old, or when this run
    saw the front page and they weren't on it).
    """
    rows = (
        (
            await db.execute(
                select(ResearchSuggestion).where(ResearchSuggestion.user_id == user_id)
            )
        )
        .scalars()
        .all()
    )
    existing = {row.dedupe_key: row for row in rows}
    chosen_keys = {d.dedupe_key for d in analysis.suggestions}
    new: list[ResearchSuggestion] = []
    for rank, draft in enumerate(analysis.suggestions):
        details = {"entities": draft.entities, **draft.details}
        row = existing.get(draft.dedupe_key)
        if row is None:
            row = ResearchSuggestion(
                id=uuid.uuid4(),
                user_id=user_id,
                type=draft.type,
                status=PENDING,
                dedupe_key=draft.dedupe_key,
                created_at=now,
            )
            db.add(row)
            new.append(row)
        elif row.status == EXPIRED:
            row.status = PENDING
            row.created_at = now
            new.append(row)
        elif row.status != PENDING:
            continue
        row.title = draft.title[:255]
        row.reasoning = draft.reasoning
        row.suggested_query = draft.suggested_query
        row.details = details
        row.rank = rank
        row.updated_at = now

    max_age = timedelta(days=TRENDING_MAX_AGE_DAYS)
    for row in rows:
        if row.status != PENDING or row.dedupe_key in chosen_keys:
            continue
        if (
            row.type == TRENDING
            and not analysis.trending_items
            and now - _utc(row.created_at) < max_age
        ):
            continue  # the front page wasn't checked: keep it for now
        row.status = EXPIRED
        row.updated_at = now
    return new


def _summary_notification(new: list[ResearchSuggestion]) -> tuple[str, str]:
    if len(new) == 1:
        return f"New research suggestion: {new[0].title}", new[0].reasoning
    titles = [row.title for row in sorted(new, key=lambda r: r.rank)]
    body = " · ".join(titles[:5]) + (" · …" if len(titles) > 5 else "")
    return f"{len(new)} new research suggestions", body


async def analyze_user(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: UUID,
    *,
    notify: bool,
    agent: ProactiveResearchAgent | None = None,
) -> dict[str, Any]:
    """Analyse one user's graph, save the suggestions and (``notify``) leave
    one notification when there are new ones (CP-4.7.3)."""
    agent = agent or ProactiveResearchAgent()
    async with sessionmaker() as db:
        analysis = await agent.analyze_knowledge_gaps(db, user_id)
        new = await store_suggestions(db, user_id, analysis, now=agent.now)
        if notify and new:
            title, body = _summary_notification(new)
            single = new[0] if len(new) == 1 else None
            add_notification(
                db,
                user_id=user_id,
                type=PROACTIVE_RESEARCH,
                title=title,
                body=body,
                suggestion_id=single.id if single else None,
                suggestion_query=single.suggested_query if single else None,
            )
        await db.commit()
        pending = await db.scalar(
            select(func.count())
            .select_from(ResearchSuggestion)
            .where(
                ResearchSuggestion.user_id == user_id,
                ResearchSuggestion.status == PENDING,
            )
        )
    set_summary(entities=analysis.entity_count, new=len(new), pending=int(pending or 0))
    by_type: dict[str, int] = {}
    for draft in analysis.suggestions:
        by_type[draft.type] = by_type.get(draft.type, 0) + 1
    return {
        "status": "ok",
        "user_id": str(user_id),
        "entities": analysis.entity_count,
        "trending_items": analysis.trending_items,
        "suggested": by_type,
        "new": len(new),
        "pending": int(pending or 0),
    }


@traced("proactive.active_users", inputs=(), output=False)
async def active_user_ids(
    sessionmaker: async_sessionmaker[AsyncSession], now: datetime
) -> list[str]:
    """Users with research activity in the last ``ACTIVE_DAYS`` days."""
    cutoff = _utc(now) - timedelta(days=ACTIVE_DAYS)
    async with sessionmaker() as db:
        rows = await db.execute(
            select(ResearchSession.user_id, func.max(ResearchSession.updated_at))
            .where(ResearchSession.user_id.is_not(None))
            .group_by(ResearchSession.user_id)
        )
        return sorted(
            str(user_id)
            for user_id, last in rows.all()
            if last is not None and _utc(last) >= cutoff
        )
