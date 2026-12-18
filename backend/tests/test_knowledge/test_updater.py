from __future__ import annotations

from app.knowledge.entities import ExtractionResult, normalize_extraction
from app.knowledge.updater import KnowledgeUpdater


class FakeExtractor:
    def __init__(self, result: ExtractionResult):
        self.result = result
        self.calls: list[dict] = []

    async def extract(self, *, query: str, answer: str) -> ExtractionResult:
        self.calls.append({"query": query, "answer": answer})
        return self.result


async def test_process_turn_stores_entities_and_relationships(kg):
    extractor = FakeExtractor(
        normalize_extraction(
            {
                "entities": [{"name": "Kafka"}, {"name": "RabbitMQ"}],
                "relationships": [
                    {"source": "Kafka", "target": "RabbitMQ", "type": "compared_with"}
                ],
            }
        )
    )
    updater = KnowledgeUpdater(extractor, kg.graph)

    out = await updater.process_turn(
        user_id=str(kg.user_a),
        session_id=str(kg.s1),
        query="Kafka vs RabbitMQ?",
        answer="They differ.",
    )

    assert out == {"entities": 2, "relationships": 1}
    assert extractor.calls == [
        {"query": "Kafka vs RabbitMQ?", "answer": "They differ."}
    ]
    graph = await kg.graph.get_session_graph(user_id=kg.user_a, session_id=kg.s1)
    assert {n.name for n in graph.nodes} == {"kafka", "rabbitmq"}
    assert len(graph.edges) == 1


async def test_empty_extraction_writes_nothing(kg):
    updater = KnowledgeUpdater(FakeExtractor(ExtractionResult()), kg.graph)

    out = await updater.process_turn(
        user_id=kg.user_a, session_id=kg.s1, query="q", answer="a"
    )

    assert out == {"entities": 0, "relationships": 0}
    assert (await kg.graph.get_full_graph(user_id=kg.user_a)).nodes == []
