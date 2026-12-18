"""CP-3.1.5: entity extraction, alias resolution, deduplication, malformed JSON."""

from __future__ import annotations

import pytest

from app.core.llm import LLMClient
from app.core.prompts import ENTITY_EXTRACTION_SYSTEM_PROMPT
from app.knowledge.entities import (
    MAX_DESCRIPTION_CHARS,
    MAX_ENTITIES,
    MAX_NAME_CHARS,
    MAX_RELATIONSHIPS,
    EntityExtractor,
    normalize_extraction,
    normalize_name,
)


class FakeLLM:
    def __init__(self, reply=None, error: Exception | None = None):
        self.reply = reply
        self.error = error
        self.calls: list[dict] = []

    async def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.reply


SAMPLE_REPLY = {
    "entities": [
        {
            "name": "Apache Kafka",
            "type": "technology",
            "description": "A distributed event streaming platform.",
            "aliases": ["Kafka"],
        },
        {
            "name": "RabbitMQ",
            "type": "technology",
            "description": "A message broker implementing AMQP.",
        },
        {"name": "AMQP", "type": "protocol", "description": "Messaging protocol."},
    ],
    "relationships": [
        {
            "source": "Kafka",
            "target": "RabbitMQ",
            "type": "compared_with",
            "context": "Kafka vs RabbitMQ for event streaming",
            "confidence": 0.9,
        },
        {"source": "RabbitMQ", "target": "AMQP", "type": "implements"},
    ],
}


class TestNormalizeName:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("Apache Kafka", "kafka"),
            ("K8s", "kubernetes"),
            ("  PostgreSQL  ", "postgresql"),
            ("Postgres", "postgresql"),
            ("Redis   Streams", "redis streams"),
            ('"FastAPI".', "fastapi"),
            ("node.js", "node.js"),
            ("", ""),
            ("  ", ""),
            (None, ""),
            (42, ""),
        ],
    )
    def test_normalizes(self, raw, expected):
        assert normalize_name(raw) == expected

    def test_long_names_are_truncated(self):
        assert len(normalize_name("x" * 400)) == MAX_NAME_CHARS


class TestNormalizeExtraction:
    @pytest.mark.parametrize(
        "raw",
        [None, [], "text", {"entities": "x", "relationships": 5}, {}],
    )
    def test_garbage_gives_empty_result(self, raw):
        result = normalize_extraction(raw)
        assert result.is_empty
        assert result.relationships == []

    def test_sample_payload(self):
        result = normalize_extraction(SAMPLE_REPLY)

        names = [e.name for e in result.entities]
        assert names == ["kafka", "rabbitmq", "amqp"]
        kafka = result.entities[0]
        assert kafka.type == "technology"
        assert kafka.aliases == ["apache kafka"]
        assert [(r.source, r.target, r.type) for r in result.relationships] == [
            ("kafka", "rabbitmq", "compared_with"),
            ("rabbitmq", "amqp", "implements"),
        ]
        assert result.relationships[0].confidence == pytest.approx(0.9)
        assert result.relationships[1].confidence == 1.0

    def test_unknown_type_becomes_concept(self):
        result = normalize_extraction(
            {"entities": [{"name": "Eventual consistency", "type": "idea"}]}
        )
        assert result.entities[0].type == "concept"

    def test_duplicates_are_merged(self):
        result = normalize_extraction(
            {
                "entities": [
                    {"name": "Kafka", "type": "idea", "description": "short"},
                    {
                        "name": "Apache Kafka",
                        "type": "technology",
                        "description": "a much longer description",
                    },
                ]
            }
        )
        assert len(result.entities) == 1
        kafka = result.entities[0]
        assert kafka.name == "kafka"
        assert kafka.type == "technology"
        assert kafka.description == "a much longer description"
        assert kafka.aliases == ["apache kafka"]

    def test_entity_named_after_an_earlier_alias_merges(self):
        result = normalize_extraction(
            {
                "entities": [
                    {"name": "PostgreSQL", "aliases": ["PG"]},
                    {"name": "pg", "description": "the same database"},
                ]
            }
        )
        assert [e.name for e in result.entities] == ["postgresql"]
        assert result.entities[0].aliases == ["pg"]
        assert result.entities[0].description == "the same database"

    def test_relationships_resolve_through_aliases(self):
        result = normalize_extraction(
            {
                "entities": [{"name": "Kubernetes"}, {"name": "Docker"}],
                "relationships": [
                    {"source": "K8s", "target": "docker", "type": "depends_on"}
                ],
            }
        )
        rel = result.relationships[0]
        assert (rel.source, rel.target) == ("kubernetes", "docker")

    def test_invalid_relationships_are_dropped(self):
        result = normalize_extraction(
            {
                "entities": [{"name": "A"}, {"name": "B"}],
                "relationships": [
                    {"source": "A", "target": "B", "type": "likes"},
                    {"source": "A", "target": "A", "type": "extends"},
                    {"source": "A", "target": "Nowhere", "type": "extends"},
                    "not a dict",
                    {"source": "A", "target": "B", "type": "extends"},
                    {"source": "a", "target": "b", "type": "extends"},
                ],
            }
        )
        assert [(r.source, r.target, r.type) for r in result.relationships] == [
            ("a", "b", "extends")
        ]

    @pytest.mark.parametrize(
        "raw_type, expected",
        [
            ("Depends On", "depends_on"),
            ("alternative-to", "alternative_to"),
            ("PART_OF", "part_of"),
        ],
    )
    def test_relationship_type_is_normalized(self, raw_type, expected):
        result = normalize_extraction(
            {
                "entities": [{"name": "A"}, {"name": "B"}],
                "relationships": [{"source": "A", "target": "B", "type": raw_type}],
            }
        )
        assert result.relationships[0].type == expected

    @pytest.mark.parametrize(
        "raw, expected",
        [(1.5, 1.0), (-2, 0.0), ("0.4", 0.4), ("high", 1.0), (float("nan"), 1.0)],
    )
    def test_confidence_is_clamped(self, raw, expected):
        result = normalize_extraction(
            {
                "entities": [{"name": "A"}, {"name": "B"}],
                "relationships": [
                    {"source": "A", "target": "B", "type": "extends", "confidence": raw}
                ],
            }
        )
        assert result.relationships[0].confidence == pytest.approx(expected)

    def test_caps_on_entities_and_relationships(self):
        entities = [{"name": f"entity {i}"} for i in range(MAX_ENTITIES + 10)]
        relationships = [
            {"source": f"entity {i}", "target": f"entity {j}", "type": "extends"}
            for i in range(10)
            for j in range(10)
            if i != j
        ]
        result = normalize_extraction(
            {"entities": entities, "relationships": relationships}
        )
        assert len(result.entities) == MAX_ENTITIES
        assert len(result.relationships) == MAX_RELATIONSHIPS

    def test_long_description_is_truncated(self):
        result = normalize_extraction(
            {"entities": [{"name": "A", "description": "word " * 500}]}
        )
        assert len(result.entities[0].description) <= MAX_DESCRIPTION_CHARS


class TestEntityExtractor:
    async def test_extracts_from_answer(self):
        llm = FakeLLM(reply=SAMPLE_REPLY)
        extractor = EntityExtractor(llm)

        result = await extractor.extract(
            query="Kafka vs RabbitMQ?", answer="Kafka [1] differs from RabbitMQ [2]."
        )

        assert [e.name for e in result.entities] == ["kafka", "rabbitmq", "amqp"]
        call = llm.calls[0]
        assert call["system"] == ENTITY_EXTRACTION_SYSTEM_PROMPT
        assert call["role"] == "entity_extraction"
        assert call["temperature"] == pytest.approx(0.1)
        assert "Kafka vs RabbitMQ?" in call["prompt"]
        assert "differs from RabbitMQ" in call["prompt"]

    async def test_empty_answer_skips_the_llm(self):
        llm = FakeLLM(reply=SAMPLE_REPLY)
        result = await EntityExtractor(llm).extract(query="q", answer="   ")
        assert result.is_empty
        assert llm.calls == []

    async def test_malformed_output_gives_empty_result(self):
        result = await EntityExtractor(FakeLLM(reply=None)).extract(
            query="q", answer="Some answer."
        )
        assert result.is_empty

    async def test_api_errors_propagate(self):
        extractor = EntityExtractor(FakeLLM(error=RuntimeError("quota")))
        with pytest.raises(RuntimeError, match="quota"):
            await extractor.extract(query="q", answer="Some answer.")

    async def test_long_answers_are_truncated(self):
        llm = FakeLLM(reply={})
        await EntityExtractor(llm, max_answer_chars=20).extract(
            query="q", answer="a" * 10 + "b" * 100
        )
        prompt = llm.calls[0]["prompt"]
        assert "a" * 10 + "b" * 10 in prompt
        assert "b" * 11 not in prompt

    def test_defaults_to_llm_client(self):
        assert isinstance(EntityExtractor()._llm, LLMClient)
