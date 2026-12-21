"""Proactive research agent (CP-4.6.1, CP-4.6.5, CP-4.7.3): gap, stale,
comparison and trending detection, choosing and saving suggestions, and the
notification for new ones."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.agents import proactive
from app.agents.proactive import (
    DISMISSED,
    EXECUTED,
    EXPIRED,
    INCOMPLETE_COMPARISON,
    KNOWLEDGE_GAP,
    PENDING,
    STALE_KNOWLEDGE,
    TRENDING,
    ProactiveResearchAgent,
    active_user_ids,
    analyze_user,
    load_entities,
)
from app.agents.trending import TrendingItem
from app.db.models import (
    Base,
    KnowledgeEntity,
    KnowledgeEntitySession,
    KnowledgeRelationship,
    Notification,
    ResearchSession,
    ResearchSuggestion,
    User,
)
from app.db.session import create_sessionmaker

NOW = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)


@pytest_asyncio.fixture
async def env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'proactive.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    user, other = uuid4(), uuid4()
    async with sm() as db:
        db.add_all([User(id=user, external_id="u1"), User(id=other, external_id="u2")])
        await db.commit()
    yield SimpleNamespace(sm=sm, user=user, other=other)
    await engine.dispose()


async def seed(
    sm: Any,
    user: UUID,
    entities: dict[str, dict[str, Any]],
    edges: list[tuple[str, ...]] = (),  # type: ignore[assignment]
    mentions: dict[str, list[str]] | None = None,
) -> dict[str, UUID]:
    """Entities by name (``type``, ``mentions``, ``days_ago``, ``aliases``);
    edges ``(a, b, session[, type])`` also record both ends in that session;
    ``mentions`` adds more name → sessions links. Sessions are made by key."""
    ids: dict[str, UUID] = {}
    sessions: dict[str, UUID] = {}

    def session(key: str) -> UUID:
        if key not in sessions:
            sessions[key] = uuid4()
        return sessions[key]

    links: set[tuple[str, str]] = set()
    for a, b, key, *_ in edges:
        links.update({(a, key), (b, key)})
    for name, keys in (mentions or {}).items():
        links.update((name, key) for key in keys)

    async with sm() as db:
        for name, spec in entities.items():
            ids[name] = uuid4()
            seen = NOW - timedelta(days=spec.get("days_ago", 1))
            db.add(
                KnowledgeEntity(
                    id=ids[name],
                    user_id=user,
                    name=name,
                    type=spec.get("type", "technology"),
                    aliases=list(spec.get("aliases", [])),
                    mention_count=spec.get("mentions", 2),
                    first_seen=seen,
                    last_seen=seen,
                )
            )
        for key in {k for _, k in links} | {e[2] for e in edges}:
            db.add(ResearchSession(id=session(key), user_id=user, updated_at=NOW))
        await db.flush()
        for a, b, key, *kind in edges:
            db.add(
                KnowledgeRelationship(
                    id=uuid4(),
                    user_id=user,
                    source_entity_id=ids[a],
                    target_entity_id=ids[b],
                    type=kind[0] if kind else "depends_on",
                    session_id=session(key),
                )
            )
        for name, key in links:
            db.add(KnowledgeEntitySession(entity_id=ids[name], session_id=session(key)))
        await db.commit()
    return ids


def agent(items: list[TrendingItem] | None = None, *, now: datetime = NOW):
    async def fetch() -> list[TrendingItem]:
        return list(items or [])

    return ProactiveResearchAgent(now=now, trending_fetcher=fetch)


async def analyze(env, items=None, *, now=NOW):
    async with env.sm() as db:
        return await agent(items, now=now).analyze_knowledge_gaps(db, env.user)


async def suggestions(
    env, status: str | None = None, *, kind: str | None = None
) -> list[ResearchSuggestion]:
    async with env.sm() as db:
        stmt = select(ResearchSuggestion).where(ResearchSuggestion.user_id == env.user)
        if status:
            stmt = stmt.where(ResearchSuggestion.status == status)
        if kind:
            stmt = stmt.where(ResearchSuggestion.type == kind)
        return list(
            (await db.execute(stmt.order_by(ResearchSuggestion.rank))).scalars()
        )


async def notifications(env) -> list[Notification]:
    async with env.sm() as db:
        return list(
            (
                await db.execute(
                    select(Notification).where(Notification.user_id == env.user)
                )
            ).scalars()
        )


HUB_EDGES = [
    ("kafka", "zookeeper", "s1"),
    ("kafka", "event streaming", "s1"),
    ("kafka", "log compaction", "s1"),
]
HUB = {
    "kafka": {"mentions": 5},
    "zookeeper": {"mentions": 3},
    "event streaming": {"type": "concept", "mentions": 1},
    "log compaction": {"type": "concept", "mentions": 1},
}


class TestKnowledgeGaps:
    @pytest.mark.asyncio
    async def test_proactive_finds_gaps(self, env):
        """Isolated entities generate suggestions."""
        await seed(
            env.sm,
            env.user,
            {
                **HUB,
                "raft": {"type": "algorithm", "mentions": 2},
                "paxos": {"type": "algorithm", "mentions": 1},
                "linus torvalds": {"type": "person", "mentions": 5},
                "mozilla": {"type": "organization", "mentions": 4},
            },
            HUB_EDGES,
            mentions={
                "raft": ["s2"],
                "paxos": ["s2"],
                "linus torvalds": ["s3"],
                "mozilla": ["s3"],
            },
        )
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        gaps = agent().find_knowledge_gaps(entities)

        names = [d.entities[0] for d in gaps]
        # zookeeper: one link; raft: none. kafka is a hub, paxos came up once,
        # people and organizations aren't topics to explore.
        assert names[:2] == ["zookeeper", "raft"]
        assert "kafka" not in names and "paxos" not in names
        assert "linus torvalds" not in names and "mozilla" not in names

        zk, raft = gaps[0], gaps[1]
        assert zk.type == KNOWLEDGE_GAP and zk.title == "Explore zookeeper"
        assert "\u201ckafka\u201d" in zk.reasoning and "3 times" in zk.reasoning
        assert "relate to kafka" in zk.suggested_query
        assert "nothing else" in raft.reasoning
        assert zk.dedupe_key == "knowledge_gap:zookeeper"


class TestStaleKnowledge:
    @pytest.mark.asyncio
    async def test_proactive_finds_stale(self, env):
        """Old technology entities trigger update suggestions."""
        await seed(
            env.sm,
            env.user,
            {
                "postgresql": {"days_ago": 45, "mentions": 4},
                "redis": {"days_ago": 10},
                "b-tree": {"type": "algorithm", "days_ago": 90},
                "mvcc": {"type": "concept", "days_ago": 60},
            },
        )
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        stale = agent().find_stale_knowledge(entities)

        assert [d.entities for d in stale] == [["postgresql"]]
        draft = stale[0]
        assert draft.type == STALE_KNOWLEDGE
        assert draft.title == "Catch up on postgresql"
        assert "6 November 2026, 45 days ago" in draft.reasoning
        assert "since November 2026" in draft.suggested_query
        assert draft.details["days_since"] == 45
        assert draft.dedupe_key == "stale_knowledge:postgresql:2026-11-06"

    @pytest.mark.asyncio
    async def test_a_later_update_makes_a_new_stale_suggestion(self, env):
        await seed(env.sm, env.user, {"postgresql": {"days_ago": 45}})
        first = (await analyze(env)).suggestions[0].dedupe_key
        later = NOW + timedelta(days=90)  # still last seen 45+90 days ago
        assert (await analyze(env, now=later)).suggestions[0].dedupe_key == first

        async with env.sm() as db:
            row = (await db.execute(select(KnowledgeEntity))).scalar_one()
            row.last_seen = NOW + timedelta(days=10)
            await db.commit()
        again = (await analyze(env, now=later)).suggestions[0]
        assert again.dedupe_key != first


class TestIncompleteComparisons:
    @pytest.mark.asyncio
    async def test_finds_alternatives_researched_apart(self, env):
        await seed(
            env.sm,
            env.user,
            {
                "kafka": {"mentions": 5},
                "rabbitmq": {"type": "service", "mentions": 3},
                "activemq": {"mentions": 1},
                "message queue": {"type": "concept"},
            },
            [
                ("kafka", "activemq", "s1", "alternative_to"),
                ("kafka", "message queue", "s1"),
                ("activemq", "rabbitmq", "s2", "compared_with"),
                ("rabbitmq", "message queue", "s2"),
            ],
        )
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        found = agent().find_incomplete_comparisons(entities)

        assert len(found) == 1
        draft = found[0]
        assert draft.type == INCOMPLETE_COMPARISON
        assert draft.title == "Compare kafka and rabbitmq"
        assert draft.suggested_query.startswith("kafka vs rabbitmq:")
        # Only the peer relation is named, not the shared depends-on topic.
        assert draft.reasoning == (
            "You researched \u201ckafka\u201d and \u201crabbitmq\u201d in separate "
            "sessions, and both come up as alternatives to \u201cactivemq\u201d, but "
            "you haven't compared them side by side."
        )
        assert draft.details == {"shared": ["activemq"]}
        assert draft.dedupe_key == "incomplete_comparison:kafka:rabbitmq"

    @pytest.mark.asyncio
    async def test_finds_implementations_of_the_same_thing(self, env):
        await seed(
            env.sm,
            env.user,
            {
                "etcd": {"type": "service", "mentions": 4},
                "consul": {"mentions": 3},
                "raft": {"type": "algorithm", "mentions": 6},
            },
            [
                ("etcd", "raft", "s1", "implements"),
                ("consul", "raft", "s2", "implements"),
            ],
        )
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        [draft] = agent().find_incomplete_comparisons(entities)
        assert draft.title == "Compare etcd and consul"
        assert "both implement \u201craft\u201d" in draft.reasoning

    @pytest.mark.asyncio
    async def test_skips_parts_together_researched_or_mismatched_pairs(self, env):
        await seed(
            env.sm,
            env.user,
            {
                "bloom filter": {"mentions": 9},
                "bit array": {"mentions": 4},
                "cuckoo filter": {"mentions": 4},
                "quotient filter": {"mentions": 3},
                "xor filter": {"mentions": 3},
                "kafka": {"mentions": 5},
                "pulsar": {"mentions": 3},
                "message queue": {"type": "concept"},
            },
            [
                # A part of it vs an alternative to it: not comparable.
                ("bit array", "bloom filter", "s1", "part_of"),
                ("cuckoo filter", "bloom filter", "s2", "alternative_to"),
                # An alternative vs an implementation of the same thing.
                ("quotient filter", "bloom filter", "s3", "implements"),
                # Researched in the same session: already compared.
                ("kafka", "message queue", "s4", "alternative_to"),
                ("pulsar", "message queue", "s4", "alternative_to"),
            ],
            mentions={"xor filter": ["s5"]},
        )
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        assert agent().find_incomplete_comparisons(entities) == []


class TestTrending:
    @pytest.mark.asyncio
    async def test_matches_whole_words_and_aliases(self, env):
        await seed(
            env.sm,
            env.user,
            {
                "rust": {"mentions": 3},
                "kubernetes": {"mentions": 4, "aliases": ["k8s"]},
                "api": {"mentions": 9},  # too generic to match headlines
                "kafka": {"mentions": 1},  # came up once
            },
        )
        items = [
            TrendingItem("Trusting trust, revisited", "https://a", "Hacker News", 900),
            TrendingItem("Rust 2.0 is out", "https://rust", "Hacker News", 300),
            TrendingItem(
                "Scaling k8s to 10k nodes", "https://k8s", "r/programming", 120
            ),
            TrendingItem("A new API for everything", "https://api", "Hacker News", 50),
            TrendingItem("Kafka at scale", "https://kafka", "Hacker News", 40),
        ]
        async with env.sm() as db:
            entities = await load_entities(db, env.user)
        found = agent().find_trending(entities, items)

        assert [d.entities[0] for d in found] == ["kubernetes", "rust"]
        k8s, rust = found
        assert k8s.type == TRENDING and k8s.title == "In the news: kubernetes"
        assert "among the hot posts on r/programming (120 points)" in k8s.reasoning
        assert rust.details["story_url"] == "https://rust"
        assert "on the Hacker News front page (300 points)" in rust.reasoning
        assert rust.suggested_query == (
            "What's new with rust? Recent discussion: Rust 2.0 is out"
        )

    @pytest.mark.asyncio
    async def test_unreachable_front_page_leaves_the_other_suggestions(self, env):
        await seed(env.sm, env.user, {"raft": {"type": "algorithm"}})

        async def broken() -> list[TrendingItem]:
            raise RuntimeError("HN down")

        async with env.sm() as db:
            result = await ProactiveResearchAgent(
                now=NOW, trending_fetcher=broken
            ).analyze_knowledge_gaps(db, env.user)
        assert result.trending_items == 0
        assert [d.type for d in result.suggestions] == [KNOWLEDGE_GAP]


class TestChoosing:
    @pytest.mark.asyncio
    async def test_a_topic_appears_in_one_suggestion_and_kinds_are_capped(self, env):
        await seed(
            env.sm,
            env.user,
            {
                # Stale and a gap: suggested once, as stale.
                "postgresql": {"days_ago": 45, "mentions": 3},
                **{
                    f"topic {i}": {"type": "concept", "mentions": 9 - i}
                    for i in range(5)
                },
            },
        )
        result = await analyze(env)
        kinds = [(d.type, d.entities[0]) for d in result.suggestions]
        assert kinds == [
            (STALE_KNOWLEDGE, "postgresql"),
            (KNOWLEDGE_GAP, "topic 0"),
            (KNOWLEDGE_GAP, "topic 1"),
            (KNOWLEDGE_GAP, "topic 2"),
        ]

    @pytest.mark.asyncio
    async def test_run_or_dismissed_ideas_are_not_suggested_again(self, env):
        await seed(
            env.sm,
            env.user,
            {f"topic {i}": {"type": "concept", "mentions": 9 - i} for i in range(5)},
        )
        await analyze_user(env.sm, env.user, notify=False, agent=agent())
        async with env.sm() as db:
            rows = list(
                (
                    await db.execute(
                        select(ResearchSuggestion).order_by(ResearchSuggestion.rank)
                    )
                ).scalars()
            )
            rows[0].status = EXECUTED
            rows[1].status = DISMISSED
            await db.commit()

        result = await analyze(env)
        assert [d.entities[0] for d in result.suggestions] == [
            "topic 2",
            "topic 3",
            "topic 4",
        ]


class TestStoring:
    @pytest.mark.asyncio
    async def test_a_second_run_adds_nothing_new(self, env):
        await seed(env.sm, env.user, {"raft": {"type": "algorithm"}})
        first = await analyze_user(env.sm, env.user, notify=False, agent=agent())
        second = await analyze_user(env.sm, env.user, notify=False, agent=agent())
        assert first["new"] == 1 and second["new"] == 0
        rows = await suggestions(env)
        assert len(rows) == 1 and rows[0].status == PENDING
        assert rows[0].details == {"entities": ["raft"], "connections": 0}

    @pytest.mark.asyncio
    async def test_suggestions_whose_reason_is_gone_expire_and_can_return(self, env):
        ids = await seed(
            env.sm, env.user, {**HUB, "raft": {"type": "algorithm"}}, HUB_EDGES
        )
        await analyze_user(env.sm, env.user, notify=False, agent=agent())
        assert {r.details["entities"][0] for r in await suggestions(env)} == {
            "zookeeper",
            "raft",
        }

        # zookeeper gets a second connection: no longer a gap.
        async with env.sm() as db:
            db.add(
                KnowledgeRelationship(
                    id=uuid4(),
                    user_id=env.user,
                    source_entity_id=ids["zookeeper"],
                    target_entity_id=ids["log compaction"],
                    type="depends_on",
                    session_id=(await db.execute(select(ResearchSession.id)))
                    .scalars()
                    .first(),
                )
            )
            await db.commit()
        await analyze_user(env.sm, env.user, notify=False, agent=agent())
        by_name = {r.details["entities"][0]: r for r in await suggestions(env)}
        assert by_name["zookeeper"].status == EXPIRED
        assert by_name["raft"].status == PENDING

        # The link goes away again: the same suggestion comes back as new.
        async with env.sm() as db:
            rel = (
                await db.execute(
                    select(KnowledgeRelationship).where(
                        KnowledgeRelationship.target_entity_id == ids["log compaction"],
                        KnowledgeRelationship.source_entity_id == ids["zookeeper"],
                    )
                )
            ).scalar_one()
            await db.delete(rel)
            await db.commit()
        result = await analyze_user(env.sm, env.user, notify=False, agent=agent())
        assert result["new"] == 1
        revived = {r.details["entities"][0]: r for r in await suggestions(env)}
        assert revived["zookeeper"].status == PENDING
        assert revived["zookeeper"].id == by_name["zookeeper"].id

    @pytest.mark.asyncio
    async def test_trending_waits_for_the_front_page_then_expires_after_a_week(
        self, env
    ):
        await seed(env.sm, env.user, {"rust": {"mentions": 3}}, [], {"rust": ["s1"]})
        story = [TrendingItem("Rust 2.0 is out", "https://rust", "Hacker News", 300)]
        await analyze_user(env.sm, env.user, notify=False, agent=agent(story))
        [row] = await suggestions(env, kind=TRENDING)

        # Front page unreachable two days later: kept.
        await analyze_user(
            env.sm, env.user, notify=False, agent=agent([], now=NOW + timedelta(days=2))
        )
        assert (await suggestions(env, kind=TRENDING))[0].status == PENDING
        # Front page seen without the story: expired.
        other = [TrendingItem("Something else", "https://x", "Hacker News", 10)]
        await analyze_user(
            env.sm,
            env.user,
            notify=False,
            agent=agent(other, now=NOW + timedelta(days=3)),
        )
        assert (await suggestions(env, kind=TRENDING))[0].status == EXPIRED
        assert row.dedupe_key.startswith("trending:rust:")

    @pytest.mark.asyncio
    async def test_unchecked_trending_expires_after_a_week(self, env):
        await seed(env.sm, env.user, {"rust": {"mentions": 3}}, [], {"rust": ["s1"]})
        story = [TrendingItem("Rust 2.0 is out", "https://rust", "Hacker News", 300)]
        await analyze_user(env.sm, env.user, notify=False, agent=agent(story))
        await analyze_user(
            env.sm, env.user, notify=False, agent=agent([], now=NOW + timedelta(days=8))
        )
        assert (await suggestions(env, kind=TRENDING))[0].status == EXPIRED


class TestAnalyzeUser:
    @pytest.mark.asyncio
    async def test_one_new_suggestion_notifies_with_a_link_to_run_it(self, env):
        await seed(env.sm, env.user, {"raft": {"type": "algorithm"}})
        result = await analyze_user(env.sm, env.user, notify=True, agent=agent())
        assert result["new"] == 1 and result["pending"] == 1
        assert result["suggested"] == {KNOWLEDGE_GAP: 1}

        [row] = await suggestions(env)
        [note] = await notifications(env)
        assert note.type == "proactive_research"
        assert note.title == "New research suggestion: Explore raft"
        assert note.body == row.reasoning
        assert note.suggestion_id == row.id
        assert note.suggestion_query == row.suggested_query

        # Nothing new next time: no second notification.
        await analyze_user(env.sm, env.user, notify=True, agent=agent())
        assert len(await notifications(env)) == 1

    @pytest.mark.asyncio
    async def test_several_new_suggestions_notify_once_with_a_summary(self, env):
        await seed(
            env.sm,
            env.user,
            {
                "postgresql": {"days_ago": 45},
                "raft": {"type": "algorithm"},
            },
        )
        await analyze_user(env.sm, env.user, notify=True, agent=agent())
        [note] = await notifications(env)
        assert note.title == "2 new research suggestions"
        assert note.body == "Catch up on postgresql · Explore raft"
        assert note.suggestion_id is None and note.suggestion_query is None

    @pytest.mark.asyncio
    async def test_without_notify_or_knowledge_nothing_is_sent(self, env):
        assert (await analyze_user(env.sm, env.user, notify=True, agent=agent())) == {
            "status": "ok",
            "user_id": str(env.user),
            "entities": 0,
            "trending_items": 0,
            "suggested": {},
            "new": 0,
            "pending": 0,
        }
        await seed(env.sm, env.user, {"raft": {"type": "algorithm"}})
        await analyze_user(env.sm, env.user, notify=False, agent=agent())
        assert await notifications(env) == []

    @pytest.mark.asyncio
    async def test_only_the_users_own_graph_is_used(self, env):
        await seed(env.sm, env.other, {"raft": {"type": "algorithm"}})
        result = await analyze_user(env.sm, env.user, notify=True, agent=agent())
        assert result["entities"] == 0 and await suggestions(env) == []

    @pytest.mark.asyncio
    async def test_a_hundred_entities_are_analysed_well_within_a_minute(self, env):
        """CP-4.8.3: proactive analysis for 100 entities < 60 s."""
        names = {
            f"tool {i}": {"mentions": 2 + i % 5, "days_ago": i} for i in range(100)
        }
        edges = [
            (f"tool {i}", f"tool {(i * 7) % 100}", f"s{i % 12}") for i in range(100)
        ]
        await seed(env.sm, env.user, names, [e for e in edges if e[0] != e[1]])
        items = [
            TrendingItem(f"tool {i} released", f"https://t/{i}", "Hacker News", i)
            for i in range(50)
        ]
        start = time.perf_counter()
        result = await analyze_user(env.sm, env.user, notify=True, agent=agent(items))
        elapsed = time.perf_counter() - start
        assert result["entities"] == 100 and result["new"] > 0
        assert elapsed < 60


class TestActiveUsers:
    @pytest.mark.asyncio
    async def test_users_with_research_in_the_last_month(self, env):
        idle = uuid4()
        async with env.sm() as db:
            db.add(User(id=idle, external_id="idle"))
            await db.flush()
            db.add_all(
                [
                    ResearchSession(
                        id=uuid4(), user_id=env.user, updated_at=NOW - timedelta(days=5)
                    ),
                    ResearchSession(
                        id=uuid4(),
                        user_id=env.user,
                        updated_at=NOW - timedelta(days=50),
                    ),
                    ResearchSession(
                        id=uuid4(), user_id=idle, updated_at=NOW - timedelta(days=40)
                    ),
                    ResearchSession(id=uuid4(), user_id=None, updated_at=NOW),
                ]
            )
            await db.commit()
        assert await active_user_ids(env.sm, NOW) == [str(env.user)]
        assert proactive.ACTIVE_DAYS == 30
