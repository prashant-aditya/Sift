"""CP-3.3.4: cross-session recall, temporal weighting, connection paths and
entity timelines (real temp ChromaDB + SQLite, fake embedder)."""

from __future__ import annotations

import math
import random
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.db.models import ResearchSession, ResearchTurn
from app.db.vector_store import VectorStore
from app.ingestion.chunker import Chunk
from app.knowledge.entities import Entity, Relationship
from app.knowledge.memory import KnowledgeMemory

NOW = datetime.now(timezone.utc)


class FakeEmbedder:
    """Returns a fixed query vector and counts calls."""

    def __init__(self, vector):
        self.vector = vector
        self.calls = 0

    async def embed(self, texts):
        self.calls += 1
        return [list(self.vector) for _ in texts]


def _chunk(chunk_id, text, embedding, *, title="Doc", url=None, source="wikipedia"):
    return Chunk(
        chunk_id=chunk_id,
        text=text,
        source_url=url or f"https://example.com/{chunk_id}",
        source_name=source,
        source_title=title,
        chunk_index=0,
        total_chunks=1,
        fetched_at=NOW,
        embedding=list(embedding),
    )


async def _add_turn(sm, session_id, query, answer="", *, at=NOW):
    async with sm() as db:
        db.add(
            ResearchTurn(
                id=uuid4(),
                session_id=session_id,
                query=query,
                answer=answer,
                created_at=at,
                updated_at=at,
            )
        )
        await db.commit()


@pytest.fixture
def store(tmp_path):
    return VectorStore(persist_dir=str(tmp_path / "chroma"))


def _memory(kg, store, vector=(1.0, 0.0, 0.0)):
    embedder = FakeEmbedder(vector)
    return KnowledgeMemory(kg.sm, store, embedder, kg.graph), embedder


class TestRecall:
    async def test_finds_chunks_from_the_users_past_sessions(self, kg, store):
        store.upsert_session_chunks(
            str(kg.s1), [_chunk("k1", "Kafka keeps an ordered log.", [1, 0, 0])]
        )
        store.upsert_session_chunks(
            str(kg.s2), [_chunk("r1", "Rust has no garbage collector.", [0, 1, 0])]
        )
        # Another user's matching chunk must never be returned.
        store.upsert_session_chunks(
            str(kg.s3), [_chunk("b1", "Kafka for user b.", [1, 0, 0])]
        )
        await _add_turn(kg.sm, kg.s1, "kafka basics")
        await _add_turn(kg.sm, kg.s2, "rust basics")
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="kafka log")

        # r1 is unrelated (similarity 0) and falls below the cut-off.
        assert [h.chunk_id for h in hits] == ["k1"]
        top = hits[0]
        assert top.session_id == str(kg.s1)
        assert top.session_name == "Untitled session"
        assert top.source_url == "https://example.com/k1"
        assert top.similarity == pytest.approx(1.0, abs=1e-3)
        assert all(h.chunk_id != "b1" for h in hits)

    async def test_recency_ranks_recent_research_higher(self, kg, store):
        old, new = kg.s1, kg.s2
        store.upsert_session_chunks(str(old), [_chunk("old", "old text", [1, 0, 0])])
        store.upsert_session_chunks(str(new), [_chunk("new", "new text", [1, 0, 0])])
        await _add_turn(kg.sm, old, "q", at=NOW - timedelta(days=100))
        await _add_turn(kg.sm, new, "q", at=NOW)
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="q")
        assert [h.chunk_id for h in hits] == ["new", "old"]
        # score *= exp(-0.01 * days)
        assert hits[1].score / hits[0].score == pytest.approx(math.exp(-1.0), rel=0.01)

        flat = await memory.recall(user_id=kg.user_a, query="q", recency=False)
        assert flat[0].score == pytest.approx(flat[1].score)

    async def test_session_date_comes_from_its_latest_turn(self, kg, store):
        store.upsert_session_chunks(str(kg.s1), [_chunk("a", "x", [1, 0, 0])])
        await _add_turn(kg.sm, kg.s1, "first", at=NOW - timedelta(days=50))
        await _add_turn(kg.sm, kg.s1, "follow-up", at=NOW - timedelta(days=2))
        memory, _ = _memory(kg, store)

        [hit] = await memory.recall(user_id=kg.user_a, query="x")
        researched = datetime.fromisoformat(hit.researched_at)
        assert abs((NOW - researched) - timedelta(days=2)) < timedelta(minutes=1)

    async def test_chunks_mentioning_known_entities_are_boosted(self, kg, store):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[Entity(name="kafka", aliases=["apache kafka"])],
        )
        store.upsert_session_chunks(
            str(kg.s1),
            [
                _chunk("plain", "Message brokers move events.", [1, 0, 0]),
                _chunk("named", "Apache Kafka moves events.", [1, 0, 0]),
            ],
        )
        await _add_turn(kg.sm, kg.s1, "brokers")
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="kafka")

        assert [h.chunk_id for h in hits] == ["named", "plain"]
        assert hits[0].matched_entities == ["kafka", "apache kafka"]
        assert hits[1].matched_entities == []
        assert hits[0].score / hits[1].score == pytest.approx(1.2, rel=0.01)

    async def test_entity_terms_match_whole_words_only(self, kg, store):
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s1, entities=[Entity(name="go")]
        )
        store.upsert_session_chunks(
            str(kg.s1), [_chunk("c", "Google is a good company.", [1, 0, 0])]
        )
        memory, _ = _memory(kg, store)

        [hit] = await memory.recall(user_id=kg.user_a, query="go")
        assert hit.matched_entities == []

    async def test_skips_archived_sessions_and_creates_no_collections(self, kg, store):
        store.upsert_session_chunks(str(kg.s1), [_chunk("a", "live", [1, 0, 0])])
        store.upsert_session_chunks(str(kg.s2), [_chunk("b", "archived", [1, 0, 0])])
        async with kg.sm() as db:
            s2 = await db.get(ResearchSession, kg.s2)
            s2.archived_at = NOW
            s2.status = "archived"
            # A live session that never stored chunks.
            db.add(ResearchSession(id=uuid4(), user_id=kg.user_a))
            await db.commit()
        before = set(store.list_collections())
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="x")

        assert [h.chunk_id for h in hits] == ["a"]
        assert set(store.list_collections()) == before

    async def test_duplicate_chunks_across_sessions_keep_the_best_score(
        self, kg, store
    ):
        store.upsert_session_chunks(str(kg.s1), [_chunk("dup", "x", [1, 0, 0])])
        store.upsert_session_chunks(str(kg.s2), [_chunk("dup", "x", [1, 0, 0])])
        await _add_turn(kg.sm, kg.s1, "q", at=NOW - timedelta(days=30))
        await _add_turn(kg.sm, kg.s2, "q", at=NOW)
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="x")

        assert len(hits) == 1
        assert hits[0].session_id == str(kg.s2)

    async def test_drops_weak_matches_and_repeated_passages(self, kg, store):
        store.upsert_session_chunks(
            str(kg.s1),
            [
                _chunk("strong", "Kafka abstract.", [1, 0, 0]),
                _chunk("copy", "  kafka   ABSTRACT. ", [0.9, 0.1, 0]),
                _chunk("weak", "Unrelated.", [0.15, 1, 0]),
            ],
        )
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="kafka")
        assert [h.chunk_id for h in hits] == ["strong"]

        lenient = KnowledgeMemory(
            kg.sm, store, FakeEmbedder((1.0, 0.0, 0.0)), kg.graph, min_similarity=0.0
        )
        assert [
            h.chunk_id for h in await lenient.recall(user_id=kg.user_a, query="k")
        ] == [
            "strong",
            "weak",
        ]

    async def test_limit_caps_results(self, kg, store):
        store.upsert_session_chunks(
            str(kg.s1),
            [_chunk(f"c{i}", f"text {i}", [1, i / 10, 0]) for i in range(8)],
        )
        memory, _ = _memory(kg, store)

        hits = await memory.recall(user_id=kg.user_a, query="x", limit=3)
        assert [h.chunk_id for h in hits] == ["c0", "c1", "c2"]

    async def test_blank_query_or_no_sessions_skips_embedding(self, kg, store):
        memory, embedder = _memory(kg, store)
        assert await memory.recall(user_id=kg.user_a, query="   ") == []
        assert await memory.recall(user_id=kg.user_a, query="x") == []  # no chunks
        assert embedder.calls == 0


def _rel(source, target, type="related_to"):
    return Relationship(source=source, target=target, type=type, confidence=0.8)


async def _seed_graph(kg, edges, *, session=None, user=None):
    user = user or kg.user_a
    session = session or kg.s1
    names = sorted({n for edge in edges for n in edge[:2]})
    resolved = await kg.graph.add_entities(
        user_id=user, session_id=session, entities=[Entity(name=n) for n in names]
    )
    await kg.graph.add_relationships(
        user_id=user,
        session_id=session,
        relationships=[_rel(*edge) for edge in edges],
        resolved=resolved,
    )


class TestFindConnections:
    async def test_returns_shortest_paths_first_in_either_direction(self, kg, store):
        # a-b-c-d chain plus a shortcut a-x-d; x->a is stored reversed.
        await _seed_graph(
            kg, [("a", "b"), ("b", "c"), ("c", "d"), ("x", "a"), ("x", "d")]
        )
        memory, _ = _memory(kg, store)

        paths = await memory.find_connections(user_id=kg.user_a, source="a", target="d")

        assert [[n.name for n in p.nodes] for p in paths] == [
            ["a", "x", "d"],
            ["a", "b", "c", "d"],
        ]
        assert [p.length for p in paths] == [2, 3]
        assert len(paths[0].edges) == 2
        assert {paths[0].edges[0].source_id, paths[0].edges[0].target_id} == {
            paths[0].nodes[0].id,
            paths[0].nodes[1].id,
        }

    async def test_respects_max_depth_and_max_paths(self, kg, store):
        await _seed_graph(kg, [("a", "b"), ("b", "c"), ("c", "d"), ("d", "e")])
        memory, _ = _memory(kg, store)

        assert (
            await memory.find_connections(
                user_id=kg.user_a, source="a", target="e", max_depth=3
            )
            == []
        )
        found = await memory.find_connections(
            user_id=kg.user_a, source="a", target="e", max_depth=4
        )
        assert [p.length for p in found] == [4]

        await _seed_graph(
            kg, [("p", f"m{i}") for i in range(6)] + [(f"m{i}", "q") for i in range(6)]
        )
        capped = await memory.find_connections(
            user_id=kg.user_a, source="p", target="q", max_paths=2
        )
        assert len(capped) == 2

    async def test_unknown_unconnected_and_same_entity(self, kg, store):
        await _seed_graph(kg, [("a", "b"), ("c", "d")])
        memory, _ = _memory(kg, store)

        assert (
            await memory.find_connections(user_id=kg.user_a, source="a", target="zzz")
            is None
        )
        assert (
            await memory.find_connections(user_id=kg.user_a, source="a", target="d")
            == []
        )
        [same] = await memory.find_connections(
            user_id=kg.user_a, source="a", target="a"
        )
        assert same.length == 0 and [n.name for n in same.nodes] == ["a"]

    async def test_other_users_edges_are_ignored(self, kg, store):
        await _seed_graph(kg, [("a", "b")])
        await _seed_graph(kg, [("a", "b")], user=kg.user_b, session=kg.s3)
        await _seed_graph(kg, [("b", "c")], user=kg.user_b, session=kg.s3)
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s1, entities=[Entity(name="c")]
        )
        memory, _ = _memory(kg, store)

        assert (
            await memory.find_connections(user_id=kg.user_a, source="a", target="c")
            == []
        )


class TestTimeline:
    async def test_lists_turns_about_the_entity_oldest_first(self, kg, store):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[Entity(name="kafka", aliases=["apache kafka"])],
        )
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s2, entities=[Entity(name="kafka")]
        )
        await _add_turn(
            kg.sm,
            kg.s2,
            "event brokers",
            "Brokers compared.",
            at=NOW - timedelta(days=9),
        )
        await _add_turn(
            kg.sm, kg.s2, "more brokers", "Still general.", at=NOW - timedelta(days=8)
        )
        await _add_turn(
            kg.sm, kg.s1, "rust intro", "Ownership.", at=NOW - timedelta(days=5)
        )
        await _add_turn(
            kg.sm,
            kg.s1,
            "log storage",
            "Apache Kafka stores logs.",
            at=NOW - timedelta(days=3),
        )
        await _add_turn(
            kg.sm,
            kg.s1,
            "kafka partitions",
            "Partitions scale.",
            at=NOW - timedelta(days=1),
        )
        memory, _ = _memory(kg, store)

        timeline = await memory.get_timeline(user_id=kg.user_a, name="Apache Kafka")

        # s2 never names kafka, so its first turn stands in for the session.
        assert [e.query for e in timeline] == [
            "event brokers",
            "log storage",
            "kafka partitions",
        ]
        assert timeline[0].session_id == str(kg.s2)
        stamps = [e.researched_at for e in timeline]
        assert stamps == sorted(stamps)

    async def test_unknown_entity_and_user_isolation(self, kg, store):
        await kg.graph.add_entities(
            user_id=kg.user_b, session_id=kg.s3, entities=[Entity(name="kafka")]
        )
        await _add_turn(kg.sm, kg.s3, "kafka for b", "kafka")
        memory, _ = _memory(kg, store)

        assert await memory.get_timeline(user_id=kg.user_a, name="kafka") is None
        assert await memory.get_timeline(user_id=kg.user_a, name="nope") is None


@pytest.mark.slow
async def test_recall_under_two_seconds_on_a_multi_session_dataset(kg, store):
    """Phase 3 exit: recall responds in <2 s (20 sessions x 50 chunks, 200
    entities, 384-dim vectors; embedding the query itself is excluded)."""
    rng = random.Random(7)
    dim = 384

    def vec():
        v = [rng.gauss(0, 1) for _ in range(dim)]
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]

    session_ids = []
    async with kg.sm() as db:
        for i in range(20):
            sid = uuid4()
            session_ids.append(sid)
            db.add(ResearchSession(id=sid, user_id=kg.user_a, name=f"Session {i}"))
        await db.commit()
    for i, sid in enumerate(session_ids):
        store.upsert_session_chunks(
            str(sid),
            [
                _chunk(f"s{i}c{j}", f"entity{j % 40} notes {i}-{j}", vec())
                for j in range(50)
            ],
        )
        await _add_turn(kg.sm, sid, f"query {i}", at=NOW - timedelta(days=i))
    await kg.graph.add_entities(
        user_id=kg.user_a,
        session_id=session_ids[0],
        entities=[Entity(name=f"entity{k}") for k in range(200)],
    )
    # Random vectors are mutually dissimilar; time the search, not the cut-off.
    memory = KnowledgeMemory(
        kg.sm, store, FakeEmbedder(vec()), kg.graph, min_similarity=-1.0
    )

    await memory.recall(user_id=kg.user_a, query="entity3 notes")  # warm-up
    started = time.perf_counter()
    hits = await memory.recall(user_id=kg.user_a, query="entity3 notes", limit=10)
    elapsed = time.perf_counter() - started

    assert len(hits) == 10
    assert elapsed < 2.0, f"recall took {elapsed:.2f}s"
