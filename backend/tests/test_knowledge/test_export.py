"""CP-3.6.1–3.6.3, 3.6.5: export formats produce valid output."""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timezone

import pytest
import yaml

from app.knowledge.export import (
    ENTITIES_DIR,
    SESSIONS_DIR,
    VAULT_ROOT,
    ExportSession,
    ExportTurn,
    build_obsidian_vault,
    dumps_json,
    knowledge_to_json,
    safe_filename,
    session_to_json,
    session_to_markdown,
)
from app.knowledge.graph import GraphData, GraphEdge, GraphNode

T0 = datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)
WIKILINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]")


def _turn(i: int, **kw) -> ExportTurn:
    data = dict(
        id=f"t{i}",
        query=f"Question {i}?",
        answer=f"Answer {i} cites [1] and [2].",
        citations=[
            {
                "id": 1,
                "title": "Kafka docs",
                "url": "https://kafka.apache.org/documentation/",
                "source_name": "duckduckgo",
                "relevance_score": 0.9,
            },
            {
                "id": 2,
                "title": "A [weird] title",
                "url": "https://example.com/a b",
                "source_name": "wikipedia",
                "relevance_score": 0.5,
            },
        ],
        created_at=T0,
        metrics={"sources_used": 2},
    )
    data.update(kw)
    return ExportTurn(**data)


def _session(sid: str = "s1", name: str = "Kafka vs RabbitMQ", turns=None):
    return ExportSession(
        id=sid,
        name=name,
        status="active",
        created_at=T0,
        updated_at=T0,
        turns=[_turn(1), _turn(2)] if turns is None else turns,
    )


def _node(nid: str, name: str, *, sessions=("s1",), type_="technology", **kw):
    return GraphNode(
        id=nid,
        name=name,
        type=type_,
        mention_count=kw.pop("mentions", 2),
        first_seen=T0.isoformat(),
        last_seen=T0.isoformat(),
        session_ids=list(sessions),
        **kw,
    )


def _graph() -> GraphData:
    return GraphData(
        nodes=[
            _node("e1", "kafka", aliases=["apache kafka"], description="A log."),
            _node("e2", "rabbitmq"),
            _node("e3", "event streaming", type_="concept"),
            # Sanitises to the same note name as e5: must stay unique.
            _node("e4", "c/c++", sessions=("s1", "gone")),
            _node("e5", "c c++", sessions=()),
        ],
        edges=[
            GraphEdge(
                id="r1",
                source_id="e1",
                target_id="e2",
                type="compared_with",
                confidence=0.9,
                context="Kafka keeps a log; RabbitMQ routes.",
            ),
            GraphEdge(
                id="r2",
                source_id="e1",
                target_id="e3",
                type="implements",
                confidence=0.8,
            ),
            # Points at an entity outside the export: dropped, not dangling.
            GraphEdge(
                id="r3",
                source_id="e1",
                target_id="missing",
                type="uses",
                confidence=0.5,
            ),
        ],
    )


class TestSafeFilename:
    @pytest.mark.parametrize(
        "raw, expected",
        [
            ("What is MVCC?", "What is MVCC"),
            ("a/b\\c:d*e|f#g^h[i]", "a b c d e f g h i"),
            ("  ..hidden.  ", "hidden"),
            ("", "untitled"),
            ("???", "untitled"),
            ("C++ & node.js", "C++ & node.js"),
        ],
    )
    def test_cleans_names(self, raw, expected):
        assert safe_filename(raw) == expected

    def test_long_names_are_cut_at_a_word(self):
        name = safe_filename("word " * 40)
        assert len(name) <= 80
        assert name.endswith("word")


class TestMarkdown:
    def test_structure_queries_answers_citations(self):
        md = session_to_markdown(
            _session(), entities=_graph().nodes[:2], exported_at=T0
        )
        assert md.startswith("# Kafka vs RabbitMQ\n")
        assert "- **Queries:** 2" in md
        assert "- **Created:** 2026-12-01 09:30 UTC" in md
        assert "**Key entities:** kafka, rabbitmq" in md
        assert "## 1. Question 1?" in md
        assert "## 2. Question 2?" in md
        assert "Answer 1 cites [1] and [2]." in md
        assert "### Sources" in md
        assert (
            "1. [Kafka docs](<https://kafka.apache.org/documentation/>) — duckduckgo"
            in md
        )
        # Brackets in titles cannot break the link; spaces in URLs are wrapped.
        assert "2. [A (weird) title](<https://example.com/a b>) — wikipedia" in md
        assert md.endswith("\n") and not md.endswith("\n\n")

    def test_empty_session_and_missing_answer(self):
        assert "_This session has no queries yet._" in session_to_markdown(
            _session(turns=[])
        )
        md = session_to_markdown(_session(turns=[_turn(1, answer="", citations=[])]))
        assert "_No answer was generated for this query._" in md
        assert "### Sources" not in md


class TestJson:
    def test_session_json_round_trips(self):
        data = json.loads(
            dumps_json(session_to_json(_session(), graph=_graph(), exported_at=T0))
        )
        assert data["format"] == "sift.session.v1"
        assert data["exported_at"] == "2026-12-01T09:30:00Z"
        assert data["session"]["name"] == "Kafka vs RabbitMQ"
        assert [t["query"] for t in data["turns"]] == ["Question 1?", "Question 2?"]
        assert data["turns"][0]["citations"][0]["url"].startswith("https://kafka")
        assert data["turns"][0]["metrics"] == {"sources_used": 2}
        assert len(data["knowledge"]["entities"]) == 5
        assert data["knowledge"]["relationships"][0]["type"] == "compared_with"

    def test_session_json_without_graph(self):
        data = session_to_json(_session())
        assert data["knowledge"] == {"entities": [], "relationships": []}

    def test_knowledge_json(self):
        data = json.loads(
            dumps_json(knowledge_to_json(_graph(), [_session()], exported_at=T0))
        )
        assert data["format"] == "sift.knowledge.v1"
        assert {e["name"] for e in data["entities"]} >= {"kafka", "rabbitmq"}
        assert data["sessions"] == [
            {
                "id": "s1",
                "name": "Kafka vs RabbitMQ",
                "created_at": "2026-12-01T09:30:00Z",
                "updated_at": "2026-12-01T09:30:00Z",
                "queries": 2,
            }
        ]

    def test_non_ascii_is_kept(self):
        raw = dumps_json(session_to_json(_session(name="Café ☕")))
        assert "Café ☕" in raw.decode("utf-8")


def _vault(graph=None, sessions=None) -> dict[str, str]:
    data = build_obsidian_vault(
        graph or _graph(),
        sessions if sessions is not None else [_session()],
        exported_at=T0,
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.testzip() is None
        return {name: zf.read(name).decode("utf-8") for name in zf.namelist()}


def _frontmatter(text: str) -> dict:
    assert text.startswith("---\n")
    end = text.index("\n---\n", 4)
    return yaml.safe_load(text[4:end])


class TestObsidianVault:
    def test_layout(self):
        files = _vault()
        root = f"{VAULT_ROOT}/"
        assert all(name.startswith(root) for name in files)
        names = {n[len(root) :] for n in files}
        assert "Sift Knowledge.md" in names
        assert f"{SESSIONS_DIR}/Kafka vs RabbitMQ.md" in names
        assert f"{ENTITIES_DIR}/kafka.md" in names
        # "c/c++" and "c c++" both clean to "c c++": both notes exist.
        assert f"{ENTITIES_DIR}/c c++.md" in names
        assert f"{ENTITIES_DIR}/c c++ (2).md" in names
        assert len([n for n in names if n.startswith(ENTITIES_DIR)]) == 5

    def test_every_wikilink_resolves(self):
        files = _vault()
        links = 0
        for name, text in files.items():
            for target, _label in WIKILINK.findall(text):
                links += 1
                assert f"{VAULT_ROOT}/{target}.md" in files, (name, target)
        assert links > 10

    def test_note_names_are_obsidian_safe(self):
        for name in _vault():
            note = name.rsplit("/", 1)[-1]
            assert not re.search(r'[\\:*?"<>|#^\[\]]', note), note

    def test_frontmatter_is_valid_yaml(self):
        files = _vault()
        kafka = _frontmatter(files[f"{VAULT_ROOT}/{ENTITIES_DIR}/kafka.md"])
        assert kafka == {
            "type": "technology",
            "aliases": ["apache kafka"],
            "mentions": 2,
            "first_seen": T0.isoformat(),
            "last_seen": T0.isoformat(),
            "tags": ["sift/entity", "sift/technology"],
        }
        session = _frontmatter(
            files[f"{VAULT_ROOT}/{SESSIONS_DIR}/Kafka vs RabbitMQ.md"]
        )
        assert session["sift_session_id"] == "s1"
        assert session["queries"] == 2

    def test_relationships_link_both_ways(self):
        files = _vault()
        kafka = files[f"{VAULT_ROOT}/{ENTITIES_DIR}/kafka.md"]
        rabbit = files[f"{VAULT_ROOT}/{ENTITIES_DIR}/rabbitmq.md"]
        assert (
            "- compared with → [[Entities/rabbitmq|rabbitmq]] — Kafka keeps a log;"
            in kafka
        )
        assert "- implements → [[Entities/event streaming|event streaming]]" in kafka
        assert "- [[Entities/kafka|kafka]] → compared with → this" in rabbit
        assert "uses" not in kafka  # edge to an entity outside the export
        assert "A log." in kafka

    def test_sessions_and_entities_backlink(self):
        files = _vault()
        kafka = files[f"{VAULT_ROOT}/{ENTITIES_DIR}/kafka.md"]
        session = files[f"{VAULT_ROOT}/{SESSIONS_DIR}/Kafka vs RabbitMQ.md"]
        assert "[[Sessions/Kafka vs RabbitMQ|Kafka vs RabbitMQ]]" in kafka
        assert "[[Entities/kafka|kafka]]" in session
        assert "## 1. Question 1?" in session
        # "c/c++" also cites a session that is not exported: no link to it.
        cpp = files[f"{VAULT_ROOT}/{ENTITIES_DIR}/c c++.md"]
        assert cpp.count("[[Sessions/") == 1

    def test_index_lists_everything(self):
        index = _vault()[f"{VAULT_ROOT}/Sift Knowledge.md"]
        assert "5 entities, 3 relationships, 1 research sessions" in index
        assert "- [[Entities/kafka|kafka]] (technology, 2 mentions)" in index
        assert "[[Sessions/Kafka vs RabbitMQ|Kafka vs RabbitMQ]]" in index

    def test_empty_vault_is_still_valid(self):
        files = _vault(GraphData(), [])
        assert list(files) == [f"{VAULT_ROOT}/Sift Knowledge.md"]
        assert "0 entities" in files[f"{VAULT_ROOT}/Sift Knowledge.md"]

    def test_duplicate_session_names_get_unique_notes(self):
        files = _vault(GraphData(), [_session("a", "Same"), _session("b", "same")])
        assert f"{VAULT_ROOT}/{SESSIONS_DIR}/Same.md" in files
        assert f"{VAULT_ROOT}/{SESSIONS_DIR}/same (2).md" in files
