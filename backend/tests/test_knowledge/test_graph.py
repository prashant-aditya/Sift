"""CP-3.2.5: knowledge graph CRUD, deduplication and traversal queries."""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.knowledge.entities import Entity, Relationship


def E(name, type="technology", description="", aliases=()):  # noqa: N802
    return Entity(name=name, type=type, description=description, aliases=list(aliases))


def R(source, target, type="compared_with", confidence=0.9, context=""):  # noqa: N802
    return Relationship(
        source=source, target=target, type=type, confidence=confidence, context=context
    )


async def _nodes(kg, user):
    graph = await kg.graph.get_full_graph(user_id=user)
    return {n.name: n for n in graph.nodes}


class TestAddEntities:
    async def test_creates_entities_linked_to_the_session(self, kg):
        resolved = await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("kafka", aliases=["apache kafka"]), E("rabbitmq")],
        )

        assert set(resolved) == {"kafka", "apache kafka", "rabbitmq"}
        assert resolved["kafka"] == resolved["apache kafka"]
        nodes = await _nodes(kg, kg.user_a)
        assert set(nodes) == {"kafka", "rabbitmq"}
        kafka = nodes["kafka"]
        assert kafka.mention_count == 1
        assert kafka.aliases == ["apache kafka"]
        assert kafka.session_ids == [str(kg.s1)]
        assert UUID(kafka.id) == resolved["kafka"]
        assert kafka.first_seen and kafka.last_seen

    async def test_reencounter_increments_mentions_and_links_sessions(self, kg):
        for session in (kg.s1, kg.s2, kg.s1):
            await kg.graph.add_entities(
                user_id=kg.user_a, session_id=session, entities=[E("kafka")]
            )

        kafka = (await _nodes(kg, kg.user_a))["kafka"]
        assert kafka.mention_count == 3
        assert kafka.session_ids == [str(kg.s1), str(kg.s2)]
        assert kafka.last_seen >= kafka.first_seen

    async def test_stored_alias_matches_a_later_name(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("postgresql", aliases=["pg"])],
        )
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s2, entities=[E("pg")]
        )

        nodes = await _nodes(kg, kg.user_a)
        assert list(nodes) == ["postgresql"]
        assert nodes["postgresql"].mention_count == 2

    async def test_new_alias_matches_an_existing_name(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s1, entities=[E("kafka")]
        )
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s2,
            entities=[E("confluent kafka", aliases=["kafka"])],
        )

        nodes = await _nodes(kg, kg.user_a)
        assert list(nodes) == ["kafka"]
        assert nodes["kafka"].aliases == ["confluent kafka"]

    async def test_one_mention_per_call_when_spellings_collide(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("postgresql", aliases=["pg"])],
        )
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s2,
            entities=[E("pg"), E("postgresql")],
        )

        assert (await _nodes(kg, kg.user_a))["postgresql"].mention_count == 2

    async def test_type_and_description_improve_over_time(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("raft", type="concept", description="short")],
        )
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s2,
            entities=[E("raft", type="algorithm", description="a longer description")],
        )

        raft = (await _nodes(kg, kg.user_a))["raft"]
        assert raft.type == "algorithm"
        assert raft.description == "a longer description"

    async def test_users_have_separate_graphs(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s1, entities=[E("kafka")]
        )
        await kg.graph.add_entities(
            user_id=kg.user_b, session_id=kg.s3, entities=[E("kafka"), E("flink")]
        )

        assert (await _nodes(kg, kg.user_a))["kafka"].mention_count == 1
        assert set(await _nodes(kg, kg.user_b)) == {"kafka", "flink"}

    async def test_empty_input_writes_nothing(self, kg):
        assert (
            await kg.graph.add_entities(
                user_id=kg.user_a, session_id=kg.s1, entities=[]
            )
            == {}
        )
        assert (
            await kg.graph.add_relationships(
                user_id=kg.user_a, session_id=kg.s1, relationships=[]
            )
            == 0
        )

    async def test_unique_conflict_is_retried_once(self, kg, monkeypatch):
        original = kg.graph._add_entities_once
        calls = []

        async def flaky(*args):
            calls.append(args)
            if len(calls) == 1:
                raise IntegrityError("insert", {}, Exception("duplicate"))
            return await original(*args)

        monkeypatch.setattr(kg.graph, "_add_entities_once", flaky)
        resolved = await kg.graph.add_entities(
            user_id=kg.user_a, session_id=kg.s1, entities=[E("kafka")]
        )

        assert len(calls) == 2
        assert "kafka" in resolved


class TestAddRelationships:
    async def test_resolves_names_and_skips_bad_edges(self, kg):
        resolved = await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("kafka", aliases=["apache kafka"]), E("rabbitmq")],
        )
        added = await kg.graph.add_relationships(
            user_id=kg.user_a,
            session_id=kg.s1,
            relationships=[
                R("apache kafka", "rabbitmq"),
                R("kafka", "rabbitmq"),
                R("kafka", "unknown thing"),
                R("kafka", "apache kafka"),
            ],
            resolved=resolved,
        )
        assert added == 1

        # The same edge in the same session is not stored twice.
        again = await kg.graph.add_relationships(
            user_id=kg.user_a,
            session_id=kg.s1,
            relationships=[R("kafka", "rabbitmq")],
        )
        assert again == 0

    async def test_resolves_from_the_database_without_a_mapping(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[E("postgresql", aliases=["pg"]), E("mysql")],
        )
        added = await kg.graph.add_relationships(
            user_id=kg.user_a,
            session_id=kg.s2,
            relationships=[R("pg", "mysql", type="alternative_to")],
        )
        assert added == 1
        graph = await kg.graph.get_session_graph(user_id=kg.user_a, session_id=kg.s2)
        assert [e.type for e in graph.edges] == ["alternative_to"]


async def _seed_streaming_graph(kg):
    """kafka—rabbitmq—amqp, kafka—zookeeper; the kafka/rabbitmq edge twice."""
    resolved = await kg.graph.add_entities(
        user_id=kg.user_a,
        session_id=kg.s1,
        entities=[E("kafka", aliases=["apache kafka"]), E("rabbitmq"), E("amqp")],
    )
    await kg.graph.add_relationships(
        user_id=kg.user_a,
        session_id=kg.s1,
        relationships=[
            R("kafka", "rabbitmq", confidence=0.5, context="first"),
            R("rabbitmq", "amqp", type="implements"),
        ],
        resolved=resolved,
    )
    resolved = await kg.graph.add_entities(
        user_id=kg.user_a,
        session_id=kg.s2,
        entities=[E("kafka"), E("rabbitmq"), E("zookeeper")],
    )
    await kg.graph.add_relationships(
        user_id=kg.user_a,
        session_id=kg.s2,
        relationships=[
            R("kafka", "rabbitmq", confidence=0.95, context="second"),
            R("kafka", "zookeeper", type="depends_on"),
        ],
        resolved=resolved,
    )


def _edge_names(graph):
    names = {n.id: n.name for n in graph.nodes}
    return {(names[e.source_id], names[e.target_id], e.type) for e in graph.edges}


class TestGraphQueries:
    async def test_entity_graph_is_one_hop(self, kg):
        await _seed_streaming_graph(kg)

        graph = await kg.graph.get_entity_graph(user_id=kg.user_a, name="Kafka")

        assert graph is not None
        assert {n.name for n in graph.nodes} == {"kafka", "rabbitmq", "zookeeper"}
        assert _edge_names(graph) == {
            ("kafka", "rabbitmq", "compared_with"),
            ("kafka", "zookeeper", "depends_on"),
        }

    async def test_entity_graph_by_alias_and_unknown(self, kg):
        await _seed_streaming_graph(kg)

        by_alias = await kg.graph.get_entity_graph(
            user_id=kg.user_a, name="apache kafka"
        )
        assert by_alias is not None and by_alias.nodes[0].name == "kafka"
        assert await kg.graph.get_entity_graph(user_id=kg.user_a, name="nope") is None
        assert await kg.graph.get_entity_graph(user_id=kg.user_b, name="kafka") is None

    async def test_session_graph_only_has_that_session(self, kg):
        await _seed_streaming_graph(kg)

        graph = await kg.graph.get_session_graph(user_id=kg.user_a, session_id=kg.s1)

        assert {n.name for n in graph.nodes} == {"kafka", "rabbitmq", "amqp"}
        assert _edge_names(graph) == {
            ("kafka", "rabbitmq", "compared_with"),
            ("rabbitmq", "amqp", "implements"),
        }
        edge = next(e for e in graph.edges if e.type == "compared_with")
        assert edge.confidence == pytest.approx(0.5)

    async def test_full_graph_aggregates_edges_across_sessions(self, kg):
        await _seed_streaming_graph(kg)

        graph = await kg.graph.get_full_graph(user_id=kg.user_a)

        assert [n.name for n in graph.nodes][:2] == ["kafka", "rabbitmq"]
        compared = [e for e in graph.edges if e.type == "compared_with"]
        assert len(compared) == 1
        assert compared[0].confidence == pytest.approx(0.95)
        assert compared[0].context == "second"
        assert len(graph.edges) == 3

    async def test_full_graph_respects_max_nodes(self, kg):
        await _seed_streaming_graph(kg)

        graph = await kg.graph.get_full_graph(user_id=kg.user_a, max_nodes=2)

        assert {n.name for n in graph.nodes} == {"kafka", "rabbitmq"}
        assert _edge_names(graph) == {("kafka", "rabbitmq", "compared_with")}

    async def test_full_graph_of_a_new_user_is_empty(self, kg):
        graph = await kg.graph.get_full_graph(user_id=kg.user_b)
        assert graph.nodes == [] and graph.edges == []


class TestSearchEntities:
    @pytest.fixture
    async def seeded(self, kg):
        await kg.graph.add_entities(
            user_id=kg.user_a,
            session_id=kg.s1,
            entities=[
                E("kafka", aliases=["apache kafka"]),
                E("kafka streams", type="library"),
                E("redpanda", description="A Kafka-compatible streaming platform."),
                E("apache pulsar", aliases=["pulsar"]),
                E("100%_done"),
            ],
        )
        return kg

    async def test_ranks_exact_then_prefix_then_description(self, seeded):
        matches = await seeded.graph.search_entities(
            user_id=seeded.user_a, query="Kafka"
        )

        assert [m.entity.name for m in matches] == [
            "kafka",
            "kafka streams",
            "redpanda",
        ]
        scores = [m.score for m in matches]
        assert scores == sorted(scores, reverse=True)

    async def test_alias_spelling_resolves(self, seeded):
        matches = await seeded.graph.search_entities(
            user_id=seeded.user_a, query="Apache Kafka"
        )
        assert matches[0].entity.name == "kafka"

    async def test_multi_word_query_matches_each_entity(self, seeded):
        matches = await seeded.graph.search_entities(
            user_id=seeded.user_a, query="kafka vs pulsar"
        )
        names = [m.entity.name for m in matches]
        assert names[:2] == ["kafka", "apache pulsar"]
        assert "kafka streams" in names

    async def test_limit_and_isolation(self, seeded):
        assert (
            len(
                await seeded.graph.search_entities(
                    user_id=seeded.user_a, query="kafka", limit=1
                )
            )
            == 1
        )
        assert (
            await seeded.graph.search_entities(user_id=seeded.user_b, query="kafka")
            == []
        )

    async def test_like_wildcards_are_literal(self, seeded):
        matches = await seeded.graph.search_entities(
            user_id=seeded.user_a, query="100%_"
        )
        assert [m.entity.name for m in matches] == ["100%_done"]
        # Unescaped, "%" would match every entity.
        percent = await seeded.graph.search_entities(user_id=seeded.user_a, query="%")
        assert [m.entity.name for m in percent] == ["100%_done"]

    async def test_blank_query(self, seeded):
        assert (
            await seeded.graph.search_entities(user_id=seeded.user_a, query=" ") == []
        )
