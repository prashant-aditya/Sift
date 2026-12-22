"""Export research sessions and the knowledge graph.

Formats:

* **Markdown**: one session as a readable ``.md`` document.
* **JSON**: one session (turns, citations, its entities), or the whole
  knowledge graph, as raw data.
* **Obsidian vault**: a ZIP with one note per entity and per session.
  Relationships and mentions become ``[[wikilinks]]``, so Obsidian's graph
  view and backlinks work.

The functions here are pure: they take loaded data and return text or
bytes, so they are easy to test.
"""

from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

import yaml

from app.knowledge.graph import GraphData, GraphEdge, GraphNode
from app.observability import traced

VAULT_ROOT = "Sift Knowledge"
ENTITIES_DIR = "Entities"
SESSIONS_DIR = "Sessions"

# Characters Obsidian (or Windows) cannot use in note names: they clash with
# link syntax ([[a|b#c^d]]) or path separators.
_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')
_MAX_NAME = 80


@dataclass
class ExportTurn:
    id: str
    query: str
    answer: str
    citations: list[dict[str, Any]]
    created_at: datetime
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExportSession:
    id: str
    name: str
    status: str
    created_at: datetime
    updated_at: datetime
    turns: list[ExportTurn] = field(default_factory=list)


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _human(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def safe_filename(name: str, *, fallback: str = "untitled") -> str:
    """A note or file name that works in Obsidian, Windows and macOS."""
    text = unicodedata.normalize("NFC", name or "")
    text = _UNSAFE_NAME.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip().strip(".").strip()
    if len(text) > _MAX_NAME:
        cut = text[:_MAX_NAME]
        text = (cut.rsplit(" ", 1)[0] if " " in cut[40:] else cut).rstrip(" .")
    return text or fallback


def _citation_line(index: int, citation: dict[str, Any]) -> str:
    title = str(citation.get("title") or citation.get("url") or "Untitled source")
    title = title.replace("[", "(").replace("]", ")")
    url = str(citation.get("url") or "")
    source = str(citation.get("source_name") or "")
    number = citation.get("id") or index
    head = f"[{title}](<{url}>)" if url else title
    return f"{number}. {head}" + (f" — {source}" if source else "")


def _turn_markdown(
    position: int, turn: ExportTurn, *, heading: str = "##"
) -> list[str]:
    lines = [
        f"{heading} {position}. {turn.query.strip()}",
        "",
        f"*Asked {_human(turn.created_at)}*",
        "",
        turn.answer.strip() or "_No answer was generated for this query._",
        "",
    ]
    if turn.citations:
        lines += [f"{heading}# Sources", ""]
        lines += [_citation_line(i, c) for i, c in enumerate(turn.citations, start=1)]
        lines.append("")
    return lines


@traced("export.markdown", inputs=(), output=False)
def session_to_markdown(
    session: ExportSession,
    *,
    entities: Optional[list[GraphNode]] = None,
    exported_at: Optional[datetime] = None,
) -> str:
    """One session as a structured Markdown document."""
    exported_at = exported_at or datetime.now(timezone.utc)
    lines = [
        f"# {session.name.strip() or 'Untitled session'}",
        "",
        f"- **Created:** {_human(session.created_at)}",
        f"- **Updated:** {_human(session.updated_at)}",
        f"- **Queries:** {len(session.turns)}",
        f"- **Session ID:** `{session.id}`",
        f"- **Exported from Sift:** {_human(exported_at)}",
        "",
    ]
    if entities:
        names = ", ".join(n.name for n in entities[:30])
        lines += [f"**Key entities:** {names}", ""]
    if not session.turns:
        lines += ["_This session has no queries yet._", ""]
    for position, turn in enumerate(session.turns, start=1):
        lines += ["---", ""]
        lines += _turn_markdown(position, turn)
    return "\n".join(lines).rstrip() + "\n"


def _turn_json(turn: ExportTurn) -> dict[str, Any]:
    return {
        "id": turn.id,
        "query": turn.query,
        "answer": turn.answer,
        "citations": turn.citations,
        "metrics": turn.metrics,
        "created_at": _iso(turn.created_at),
    }


@traced("export.session_json", inputs=(), output=False)
def session_to_json(
    session: ExportSession,
    *,
    graph: Optional[GraphData] = None,
    exported_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """One session as raw data: the session, its turns with citations, and
    the entities and relationships extracted from it."""
    exported_at = exported_at or datetime.now(timezone.utc)
    return {
        "format": "sift.session.v1",
        "exported_at": _iso(exported_at),
        "session": {
            "id": session.id,
            "name": session.name,
            "status": session.status,
            "created_at": _iso(session.created_at),
            "updated_at": _iso(session.updated_at),
        },
        "turns": [_turn_json(t) for t in session.turns],
        "knowledge": {
            "entities": [n.model_dump() for n in (graph.nodes if graph else [])],
            "relationships": [e.model_dump() for e in (graph.edges if graph else [])],
        },
    }


@traced("export.knowledge_json", inputs=(), output=False)
def knowledge_to_json(
    graph: GraphData,
    sessions: list[ExportSession],
    *,
    exported_at: Optional[datetime] = None,
) -> dict[str, Any]:
    """The whole knowledge graph plus an index of the sessions it cites."""
    exported_at = exported_at or datetime.now(timezone.utc)
    return {
        "format": "sift.knowledge.v1",
        "exported_at": _iso(exported_at),
        "entities": [n.model_dump() for n in graph.nodes],
        "relationships": [e.model_dump() for e in graph.edges],
        "sessions": [
            {
                "id": s.id,
                "name": s.name,
                "created_at": _iso(s.created_at),
                "updated_at": _iso(s.updated_at),
                "queries": len(s.turns),
            }
            for s in sessions
        ],
    }


def dumps_json(data: dict[str, Any]) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


# --- Obsidian ---------------------------------------------------------------


class _NoteNames:
    """Unique note names per folder (case-insensitive, as on macOS/Windows)."""

    def __init__(self) -> None:
        self._taken: set[str] = set()

    def claim(self, folder: str, wanted: str) -> str:
        base = safe_filename(wanted)
        name, n = base, 2
        while f"{folder}/{name}".casefold() in self._taken:
            name = f"{base} ({n})"
            n += 1
        self._taken.add(f"{folder}/{name}".casefold())
        return name


def _link(folder: str, note: str, label: Optional[str] = None) -> str:
    """A path-qualified wikilink, so equal names in two folders never clash."""
    shown = (label or note).replace("|", "/").replace("]", ")").replace("[", "(")
    return f"[[{folder}/{note}|{shown}]]"


def _frontmatter(data: dict[str, Any]) -> list[str]:
    body = yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=None
    ).strip()
    return ["---", body, "---", ""]


def _edge_line(
    edge: GraphEdge,
    *,
    outgoing: bool,
    other: str,
    entity_notes: dict[str, str],
    names: dict[str, str],
) -> str:
    rel = edge.type.replace("_", " ")
    target = _link(ENTITIES_DIR, entity_notes[other], names[other])
    line = f"- {rel} → {target}" if outgoing else f"- {target} → {rel} → this"
    context = edge.context.strip().replace("\n", " ")
    return line + (f" — {context}" if context else "")


@traced("export.obsidian_vault", inputs=(), output=False)
def build_obsidian_vault(
    graph: GraphData,
    sessions: list[ExportSession],
    *,
    exported_at: Optional[datetime] = None,
) -> bytes:
    """A ZIP of a ready-to-open Obsidian vault (``Sift Knowledge/``).

    Every wikilink in the vault points at a note that is in the ZIP.
    """
    exported_at = exported_at or datetime.now(timezone.utc)
    names = _NoteNames()
    entity_notes = {n.id: names.claim(ENTITIES_DIR, n.name) for n in graph.nodes}
    entity_names = {n.id: n.name for n in graph.nodes}
    session_notes = {s.id: names.claim(SESSIONS_DIR, s.name) for s in sessions}
    session_by_id = {s.id: s for s in sessions}

    outgoing: dict[str, list[GraphEdge]] = {}
    incoming: dict[str, list[GraphEdge]] = {}
    for edge in graph.edges:
        if edge.source_id in entity_notes and edge.target_id in entity_notes:
            outgoing.setdefault(edge.source_id, []).append(edge)
            incoming.setdefault(edge.target_id, []).append(edge)

    entities_by_session: dict[str, list[GraphNode]] = {}
    for node in graph.nodes:
        for sid in node.session_ids:
            if sid in session_by_id:
                entities_by_session.setdefault(sid, []).append(node)

    files: dict[str, str] = {}

    for node in graph.nodes:
        lines = _frontmatter(
            {
                "type": node.type,
                "aliases": list(node.aliases),
                "mentions": node.mention_count,
                "first_seen": node.first_seen,
                "last_seen": node.last_seen,
                "tags": ["sift/entity", f"sift/{safe_filename(node.type)}"],
            }
        )
        lines += [f"# {node.name}", ""]
        if node.description:
            lines += [node.description.strip(), ""]
        out_edges = outgoing.get(node.id, [])
        in_edges = incoming.get(node.id, [])
        if out_edges or in_edges:
            lines += ["## Relationships", ""]
            lines += [
                _edge_line(
                    e,
                    outgoing=True,
                    other=e.target_id,
                    entity_notes=entity_notes,
                    names=entity_names,
                )
                for e in out_edges
            ]
            lines += [
                _edge_line(
                    e,
                    outgoing=False,
                    other=e.source_id,
                    entity_notes=entity_notes,
                    names=entity_names,
                )
                for e in in_edges
            ]
            lines.append("")
        cited = [sid for sid in node.session_ids if sid in session_by_id]
        if cited:
            lines += ["## Research sessions", ""]
            lines += [
                f"- {_link(SESSIONS_DIR, session_notes[sid], session_by_id[sid].name)}"
                for sid in cited
            ]
            lines.append("")
        files[f"{ENTITIES_DIR}/{entity_notes[node.id]}.md"] = "\n".join(lines)

    for session in sessions:
        lines = _frontmatter(
            {
                "sift_session_id": session.id,
                "created": _iso(session.created_at),
                "updated": _iso(session.updated_at),
                "queries": len(session.turns),
                "tags": ["sift/session"],
            }
        )
        lines += [f"# {session.name.strip() or 'Untitled session'}", ""]
        mentioned = entities_by_session.get(session.id, [])
        if mentioned:
            links = ", ".join(
                _link(ENTITIES_DIR, entity_notes[n.id], n.name) for n in mentioned
            )
            lines += [f"**Entities:** {links}", ""]
        for position, turn in enumerate(session.turns, start=1):
            lines += _turn_markdown(position, turn)
        files[f"{SESSIONS_DIR}/{session_notes[session.id]}.md"] = "\n".join(lines)

    index = [
        "# Sift knowledge",
        "",
        f"Exported from Sift on {_human(exported_at)}: "
        f"{len(graph.nodes)} entities, {len(graph.edges)} relationships, "
        f"{len(sessions)} research sessions.",
        "",
        "Open this folder as a vault in Obsidian; the graph view shows how "
        "entities connect.",
        "",
    ]
    if graph.nodes:
        index += ["## Entities", ""]
        index += [
            f"- {_link(ENTITIES_DIR, entity_notes[n.id], n.name)} ({n.type}, "
            f"{n.mention_count} mention{'s' if n.mention_count != 1 else ''})"
            for n in graph.nodes
        ]
        index.append("")
    if sessions:
        index += ["## Research sessions", ""]
        index += [
            f"- {_link(SESSIONS_DIR, session_notes[s.id], s.name)} "
            f"({_human(s.created_at)})"
            for s in sessions
        ]
        index.append("")
    files["Sift Knowledge.md"] = "\n".join(index)

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path, text in sorted(files.items()):
            zf.writestr(f"{VAULT_ROOT}/{path}", text.rstrip() + "\n")
    return buffer.getvalue()
