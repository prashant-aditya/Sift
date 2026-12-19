from __future__ import annotations

import httpx
import pytest
import respx

from app.sources.text import key_terms, keywords, search_phrase
from app.sources.wikipedia import WikipediaAdapter, _SEARCH_API


@pytest.mark.parametrize(
    "query, expected",
    [
        (
            "How does PostgreSQL MVCC create dead or obsolete row versions "
            "during UPDATE and DELETE operations?",
            ["postgresql", "mvcc", "update"],
        ),
        ("Kafka vs RabbitMQ for event streaming", ["kafka", "rabbitmq", "streaming"]),
        (
            "Is C++ faster than node.js for HTTP/2 servers?",
            ["c++", "node.js", "http/2"],
        ),
        (
            "What role do the visibility map and free space map play in "
            "allowing VACUUM to reclaim disk space?",
            ["visibility", "vacuum", "reclaim"],
        ),
        ("how does it work?", []),
    ],
)
def test_key_terms_prefer_technical_words(query, expected):
    assert key_terms(query, 3) == expected


def test_keywords_keep_order_and_cap():
    assert keywords("How do Kafka and kafka streams work?") == ["kafka", "streams"]
    assert len(keywords(" ".join(f"w{i}" for i in range(30)), max_words=5)) == 5


def test_search_phrase_keeps_short_queries():
    assert search_phrase("  Apache Kafka  ") == "Apache Kafka"
    assert search_phrase("What is a CRDT?") == "What is a CRDT?"
    long = "How does the VACUUM process remove dead row versions in PostgreSQL?"
    assert search_phrase(long, 3) == "vacuum versions postgresql"


@respx.mock
async def test_wikipedia_searches_key_terms_for_long_questions():
    route = respx.get(_SEARCH_API).mock(
        return_value=httpx.Response(200, json={"query": {"search": []}})
    )
    await WikipediaAdapter().search(
        "How does PostgreSQL MVCC create dead row versions during UPDATE?"
    )
    assert route.calls[0].request.url.params["srsearch"] == (
        "postgresql mvcc versions update"
    )  # up to 4 terms
