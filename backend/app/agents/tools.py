"""The research agent's tools (CP-4.2.x).

Every tool wraps infrastructure the fixed pipeline already uses: source
adapters (searched with the shared ``safe_search``), the ingestion pipeline,
the session's vector collection and ``KnowledgeMemory``.  ``ResearchEnv``
holds those for one run; ``AgentToolRegistry.execute`` times, traces and logs
every call (CP-4.2.7).
"""

from __future__ import annotations

import asyncio
import functools
import importlib
import inspect
import logging
import re
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Optional, Protocol, Sequence
from uuid import UUID

from pydantic import BaseModel, Field

from app.agents.state import (
    AGENT_EXPANDED_TAG,
    AgentState,
    VerificationResult,
)
from app.core.prompts import AGENT_VERIFY_SYSTEM_PROMPT, AGENT_VERIFY_USER_TEMPLATE
from app.ingestion.chunker import Chunk
from app.observability import span
from app.retrieval.bm25 import BM25Index
from app.sources.base import SourceAdapter, SourceResult
from app.sources.registry import SourceRegistry
from app.sources.search import safe_search
from app.sources.text import keywords, search_phrase

logger = logging.getLogger(__name__)

#: At most this many queries per search-like action.
MAX_QUERIES_PER_ACTION = 4
#: Sources a claim is checked against first (closest to primary sources).
VERIFY_PREFERRED_SOURCES = ("wikipedia", "arxiv", "stackoverflow")


class _Ingestion(Protocol):
    async def process(self, source_results: list[SourceResult]) -> list[Chunk]: ...


class _JsonLLM(Protocol):
    async def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = ...,
        max_tokens: int = ...,
    ) -> Optional[dict[str, Any]]: ...


# ---------------------------------------------------------------------------
# Results and audit records
# ---------------------------------------------------------------------------


class ToolResult(BaseModel):
    """What a tool produced; the loop folds it into the agent's state."""

    summary: str
    results_count: int = 0
    chunks: list[Chunk] = Field(default_factory=list)
    #: (source, query) pairs this call searched
    searched: list[tuple[str, str]] = Field(default_factory=list)
    #: This call's per-source totals: {"results", "latency_ms", "error"}
    source_stats: dict[str, dict[str, Any]] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    verification: Optional[VerificationResult] = None
    recalled: int = 0
    tags: list[str] = Field(default_factory=list)
    error: Optional[str] = None

    @property
    def source_urls(self) -> list[str]:
        seen: dict[str, None] = {}
        for c in self.chunks:
            if c.source_url:
                seen.setdefault(c.source_url, None)
        return list(seen)


class ToolExecution(BaseModel):
    """One audited tool run (CP-4.2.7)."""

    tool: str
    params: dict[str, Any]
    started_at: datetime
    duration_ms: int
    results_count: int
    summary: str
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# The infrastructure tools work through
# ---------------------------------------------------------------------------


class ResearchEnv:
    """Sources, ingestion, storage, memory and the LLM for one agent run.

    Keeps running per-source totals (``source_stats``) across every search
    of the run, so the client's source indicators show the whole run.
    """

    def __init__(
        self,
        *,
        session_id: str,
        source_registry: SourceRegistry,
        ingestion: _Ingestion,
        vector_store: Any,
        max_results: int,
        allowed_sources: Optional[Sequence[str]] = None,
        memory: Any = None,
        user_id: Optional[UUID] = None,
        llm: Optional[_JsonLLM] = None,
        preferred: Sequence[str] = (),
    ) -> None:
        self.session_id = session_id
        #: A specialist's preferred sources: searched when a tool names none.
        self.preferred = tuple(preferred)
        self._registry = source_registry
        self._ingestion = ingestion
        self._vector_store = vector_store
        self.max_results = max_results
        self._allowed = [s for s in (allowed_sources or [])]
        self.memory = memory
        self.user_id = user_id
        self.llm = llm
        self.source_stats: dict[str, dict[str, Any]] = {}
        self.errors: list[str] = []
        self.results_total = 0

    # -- sources ---------------------------------------------------------

    @property
    def allowed_sources(self) -> list[str]:
        """The sources the user chose (empty: any available source)."""
        return list(self._allowed)

    def available_adapters(self) -> list[SourceAdapter]:
        """Sources the agent may search: the user's selection when it names
        available sources, otherwise every available source."""
        available = self._registry.get_available()
        if self._allowed:
            chosen = [a for a in available if a.name in self._allowed]
            if chosen:
                return chosen
        return available

    def available_sources(self) -> list[str]:
        return [a.name for a in self.available_adapters()]

    def pick(
        self,
        requested: Optional[Sequence[str]] = None,
        *,
        prefer: Optional[Sequence[str]] = None,
    ) -> list[SourceAdapter]:
        """The allowed adapters named in *requested*; when none match, the
        *prefer* ones (default: this agent's preferred sources) that are
        allowed; failing that, every allowed one."""
        allowed = self.available_adapters()
        by_name = {a.name: a for a in allowed}
        for names in (requested or [], self.preferred if prefer is None else prefer):
            chosen = [
                by_name[n]
                for n in dict.fromkeys(str(x).lower() for x in names)
                if n in by_name
            ]
            if chosen:
                return chosen
        return allowed

    # -- searching and storing --------------------------------------------

    async def search(
        self,
        adapters: Sequence[SourceAdapter],
        queries: Sequence[str],
        *,
        state: AgentState,
    ) -> tuple[list[SourceResult], ToolResult]:
        """Search each adapter with each query it hasn't run yet.

        Returns the new results (URLs the agent already has are dropped)
        and a partial ``ToolResult`` with what was searched and per-source
        stats.
        """
        pairs = [
            (a, q)
            for a in adapters
            for q in queries
            if q.strip() and not state.searched_with(a.name, q)
        ]
        partial = ToolResult(summary="")
        if not pairs:
            return [], partial

        outcomes = await asyncio.gather(
            *(safe_search(a, q, self.max_results) for a, q in pairs)
        )
        known = state.known_urls()
        fresh: list[SourceResult] = []
        seen_now: set[str] = set()
        for (adapter, query), out in zip(pairs, outcomes):
            partial.searched.append((adapter.name, query))
            stats = partial.source_stats.setdefault(
                adapter.name, {"results": 0, "latency_ms": 0, "error": None}
            )
            results: list[SourceResult] = list(out["results"])
            stats["results"] += len(results)
            stats["latency_ms"] = max(
                stats["latency_ms"], int(out.get("latency_ms") or 0)
            )
            if out["error"]:
                stats["error"] = stats["error"] or out["error"]
                message = f"{adapter.name}: {out['error']}"
                if message not in partial.errors:
                    partial.errors.append(message)
            for r in results:
                if r.url and (r.url in known or r.url in seen_now):
                    continue
                if r.url:
                    seen_now.add(r.url)
                fresh.append(r)

        # Running totals for the whole run.
        for name, st in partial.source_stats.items():
            total = self.source_stats.setdefault(
                name, {"results": 0, "latency_ms": 0, "error": None}
            )
            total["results"] += st["results"]
            total["latency_ms"] = max(total["latency_ms"], st["latency_ms"])
            if st["error"] and not total["results"]:
                total["error"] = st["error"]
            elif total["results"]:
                total["error"] = None
        for message in partial.errors:
            if message not in self.errors:
                self.errors.append(message)
        self.results_total += len(fresh)
        return fresh, partial

    async def ingest(self, results: list[SourceResult]) -> list[Chunk]:
        """Extract, chunk and embed *results*, and store them in the
        session's collection (so retrieval, follow-ups and recall see them)."""
        if not results:
            return []
        chunks = await self._ingestion.process(results)
        if chunks:
            from app.db.vector_store import VectorStore

            collection = VectorStore.collection_name_for_session(self.session_id)
            try:
                with span("vector_store.upsert", collection=collection) as step:
                    await asyncio.to_thread(
                        self._vector_store.upsert_chunks, collection, chunks
                    )
                    step.set_attr(chunks=len(chunks))
            except Exception:
                logger.exception("Agent: storing %d chunks failed", len(chunks))
        return chunks


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def broader_query(text: str) -> str:
    """A shorter, broader version of *text* for a search that found little:
    its key terms, or, when it is already short, all but its last word."""
    base = text.strip()
    phrase = search_phrase(base, max_terms=3)
    if phrase.lower() != base.lower():
        return phrase
    words = keywords(base)
    return " ".join(words[:-1]) if len(words) > 1 else base


def _summarize(results_count: int, chunks: int, partial: ToolResult, what: str) -> str:
    sources = sorted(n for n, st in partial.source_stats.items() if st["results"])
    failed = sorted(
        n for n, st in partial.source_stats.items() if st["error"] and not st["results"]
    )
    text = f"{what}: {results_count} new results ({chunks} passages)"
    if sources:
        text += " from " + ", ".join(sources)
    if failed:
        text += "; failed: " + ", ".join(failed)
    return text


class AgentTool(ABC):
    """A capability the agent can call by name.

    ``name`` is what the model writes as its action; ``description`` tells
    the model what the tool does and which params it takes. Add your own
    with ``AGENT_EXTRA_TOOLS`` (docs/adding-agent-tools.md).
    """

    name: str = ""
    description: str = ""
    #: Shown as the step's reasoning when the model gives none.
    default_reasoning: str = ""

    @abstractmethod
    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult: ...


class SearchTool(AgentTool):
    """Fan out queries over chosen sources (CP-4.2.2)."""

    name = "search"
    description = (
        "Search sources with keyword queries. "
        'params: {"queries": ["3-8 word query", ...] (1-4), "sources": ["name", ...] (optional)}'
    )

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        queries = _as_list(params.get("queries") or params.get("query"))
        if not queries:
            # Sub-questions not searched yet, else the question itself.
            searched = set(state.unique_queries())
            queries = [
                q for q in state.sub_queries_generated if q.lower() not in searched
            ]
            queries = queries or [state.topic]
        queries = list(dict.fromkeys(queries))[:MAX_QUERIES_PER_ACTION]
        adapters = env.pick(_as_list(params.get("sources")))
        results, partial = await env.search(adapters, queries, state=state)
        if not partial.searched:
            return ToolResult(summary="Already searched these queries on these sources")
        chunks = await env.ingest(results)
        partial.chunks = chunks
        partial.results_count = len(results)
        partial.summary = _summarize(len(results), len(chunks), partial, "Searched")
        return partial


class RefineTool(AgentTool):
    """Rewrite a query that found too little and run it on the same sources
    (CP-4.2.3)."""

    name = "refine"
    description = (
        "Re-run a query that found little, reworded. "
        'params: {"failed_query": "...", "new_query": "reworded 3-8 word query", "sources": [...] (optional)}'
    )

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        failed = str(params.get("failed_query") or "").strip()
        new_query = str(params.get("new_query") or "").strip()
        if not new_query:
            new_query = broader_query(failed or state.topic)
        # The sources the failed query ran on, unless the agent named others.
        sources = _as_list(params.get("sources"))
        if not sources and failed:
            sources = [
                s
                for s, qs in state.sources_searched.items()
                if failed.lower() in (q.lower() for q in qs)
            ]
        adapters = env.pick(sources)
        results, partial = await env.search(adapters, [new_query], state=state)
        if not partial.searched:
            return ToolResult(
                summary=f'Already searched "{new_query}" on these sources'
            )
        chunks = await env.ingest(results)
        partial.chunks = chunks
        partial.results_count = len(results)
        partial.summary = _summarize(
            len(results), len(chunks), partial, f'Refined to "{new_query}"'
        )
        return partial


class VerifyTool(AgentTool):
    """Check one claim against primary-leaning sources (CP-4.2.4)."""

    name = "verify"
    description = (
        "Cross-check one specific claim against primary sources. "
        'params: {"claim": "the claim, one sentence", "sources": [...] (optional)}'
    )

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        claim = str(params.get("claim") or "").strip()
        if not claim:
            return ToolResult(summary="No claim given to verify", error="missing claim")
        adapters = env.pick(
            _as_list(params.get("sources")), prefer=VERIFY_PREFERRED_SOURCES
        )
        query = search_phrase(claim, max_terms=4)
        results, partial = await env.search(adapters, [query], state=state)
        chunks = await env.ingest(results)

        # The passages most about the claim, from new and earlier evidence.
        pool = chunks + [
            c
            for c in state.gathered_knowledge
            if c.chunk_id not in {x.chunk_id for x in chunks}
        ]
        passages = _best_passages(claim, pool, limit=6)
        verdict = await _judge_claim(env.llm, claim, passages)
        partial.chunks = chunks
        partial.results_count = len(results)
        partial.verification = verdict
        partial.summary = f'Claim {verdict.verdict}: "{claim[:100]}"' + (
            f" ({verdict.note[:140]})" if verdict.note else ""
        )
        return partial


class RecallTool(AgentTool):
    """Look in the user's earlier research (CP-4.2.5)."""

    name = "recall"
    description = (
        "Look for relevant passages in the user's past research sessions. "
        'params: {"query": "what to look for"}'
    )

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        if env.memory is None or env.user_id is None:
            return ToolResult(summary="No past research to recall (not signed in)")
        query = str(params.get("query") or "").strip() or state.topic
        hits = await env.memory.recall(user_id=env.user_id, query=query, limit=6)
        known = {c.chunk_id for c in state.gathered_knowledge}
        now = datetime.now(timezone.utc)
        chunks: list[Chunk] = []
        sessions: dict[str, None] = {}
        for hit in hits:
            # Passages from this session are already in the evidence.
            if hit.session_id == state.session_id:
                continue
            chunk_id = f"recall:{hit.chunk_id}"
            if chunk_id in known:
                continue
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    text=hit.text,
                    source_url=hit.source_url,
                    source_name=hit.source_name,
                    source_title=hit.source_title,
                    chunk_index=0,
                    total_chunks=1,
                    fetched_at=now,
                )
            )
            sessions.setdefault(hit.session_name, None)
        summary = f'Recalled {len(chunks)} passages for "{query[:80]}"'
        if sessions:
            summary += " from: " + "; ".join(s[:60] for s in list(sessions)[:3])
        return ToolResult(
            summary=summary,
            results_count=len(chunks),
            chunks=chunks,
            recalled=len(chunks),
        )


class ExpandTool(AgentTool):
    """Research a related topic found in the results (CP-4.2.6)."""

    name = "expand"
    description = (
        "Research a closely related topic the results point to. "
        'params: {"topic": "3-8 word topic", "sources": [...] (optional)}'
    )

    async def run(
        self, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        topic = str(params.get("topic") or "").strip()
        if not topic:
            return ToolResult(
                summary="No topic given to expand into", error="missing topic"
            )
        adapters = env.pick(_as_list(params.get("sources")))
        results, partial = await env.search(adapters, [topic], state=state)
        for r in results:
            tags = list(r.metadata.get("tags") or [])
            if AGENT_EXPANDED_TAG not in tags:
                r.metadata["tags"] = [*tags, AGENT_EXPANDED_TAG]
        chunks = await env.ingest(results)
        partial.chunks = chunks
        partial.results_count = len(results)
        partial.tags = [AGENT_EXPANDED_TAG]
        partial.summary = _summarize(
            len(results), len(chunks), partial, f'Expanded into "{topic}"'
        )
        return partial


def _best_passages(text: str, chunks: list[Chunk], *, limit: int) -> list[Chunk]:
    if not chunks:
        return []
    index = BM25Index().fit([c.text for c in chunks])
    hits = index.query(text, top_k=min(limit, len(chunks)))
    ranked = [chunks[h.doc_index] for h in hits]
    return ranked or chunks[:limit]


async def _judge_claim(
    llm: Optional[_JsonLLM], claim: str, passages: list[Chunk]
) -> VerificationResult:
    urls = list(dict.fromkeys(c.source_url for c in passages if c.source_url))
    if not passages:
        return VerificationResult(
            claim=claim, verdict="unclear", note="No evidence found for this claim"
        )
    if llm is None:
        # Without a model: supported only if the passages mention the
        # claim's key words at all; never "contradicted".
        terms = keywords(claim)
        text = " ".join(c.text.lower() for c in passages)
        covered = sum(1 for t in terms if t in text) / max(1, len(terms))
        verdict = "supported" if covered >= 0.8 else "unclear"
        return VerificationResult(
            claim=claim, verdict=verdict, note="Keyword check only", evidence_urls=urls
        )

    numbered = "\n\n".join(
        f"[{i}] ({c.source_name} — {c.source_title})\n{c.text[:700]}"
        for i, c in enumerate(passages, 1)
    )
    try:
        data = await llm.generate_json(
            system=AGENT_VERIFY_SYSTEM_PROMPT,
            prompt=AGENT_VERIFY_USER_TEMPLATE.format(claim=claim, passages=numbered),
            role="agent_verify",
            temperature=0.0,
            max_tokens=300,
        )
    except Exception:
        logger.exception("Agent: claim check failed")
        data = None
    if not data:
        return VerificationResult(
            claim=claim, verdict="unclear", note="The check failed", evidence_urls=urls
        )
    verdict = str(data.get("verdict") or "unclear").lower()
    if verdict not in ("supported", "contradicted", "unclear"):
        verdict = "unclear"
    picked: list[str] = []
    for n in data.get("evidence") or []:
        try:
            c = passages[int(n) - 1]
        except (ValueError, TypeError, IndexError):
            continue
        if c.source_url and c.source_url not in picked:
            picked.append(c.source_url)
    return VerificationResult(
        claim=claim,
        verdict=verdict,  # type: ignore[arg-type]
        note=str(data.get("note") or "")[:300],
        evidence_urls=picked or urls,
    )


# ---------------------------------------------------------------------------
# Extra tools (AGENT_EXTRA_TOOLS)
# ---------------------------------------------------------------------------

#: The built-in tools' names.
BUILTIN_TOOLS = ("search", "refine", "verify", "recall", "expand")
#: Actions the loop handles itself; no tool may take these names.
RESERVED_ACTIONS = ("decompose", "synthesize", "dispatch")
_TOOL_NAME = re.compile(r"[a-z][a-z0-9_]{1,31}")


def load_tool_class(entry: str) -> type[AgentTool]:
    """The ``AgentTool`` subclass named by *entry*
    (``"package.module:ClassName"``). Raises when it can't be used."""
    module_name, sep, attr = entry.strip().partition(":")
    if not sep or not module_name or not attr:
        raise ValueError("expected 'package.module:ClassName'")
    module = importlib.import_module(module_name)
    cls = getattr(module, attr, None)
    if not (isinstance(cls, type) and issubclass(cls, AgentTool)):
        raise TypeError(f"{attr} is not an AgentTool subclass")
    if inspect.isabstract(cls):
        raise TypeError(f"{attr} does not implement run()")
    if not _TOOL_NAME.fullmatch(cls.name or ""):
        raise ValueError(
            f"tool name {cls.name!r} must be 2-32 lowercase letters, digits or _"
        )
    if not (cls.description or "").strip():
        raise ValueError(f"tool '{cls.name}' needs a description")
    return cls


@functools.lru_cache(maxsize=8)
def _tool_classes(spec: str) -> tuple[type[AgentTool], ...]:
    """The usable classes in *spec*. Broken entries are logged once and
    skipped, so a bad entry never stops research."""
    taken = {*BUILTIN_TOOLS, *RESERVED_ACTIONS}
    classes: list[type[AgentTool]] = []
    for entry in (e.strip() for e in spec.split(",")):
        if not entry:
            continue
        try:
            cls = load_tool_class(entry)
        except Exception as exc:
            logger.warning("Skipping agent tool %r: %s", entry, exc)
            continue
        if cls.name in taken:
            logger.warning(
                "Skipping agent tool %r: the name '%s' is taken", entry, cls.name
            )
            continue
        taken.add(cls.name)
        classes.append(cls)
        logger.info("Agent tool '%s' enabled (%s)", cls.name, entry)
    return tuple(classes)


def configured_tools(spec: Optional[str] = None) -> list[AgentTool]:
    """New instances of the extra tools in *spec* (default: the
    ``AGENT_EXTRA_TOOLS`` setting)."""
    if spec is None:
        from app.config import get_settings

        spec = get_settings().agent_extra_tools
    tools: list[AgentTool] = []
    for cls in _tool_classes(spec or ""):
        try:
            tools.append(cls())
        except Exception as exc:
            logger.warning("Skipping agent tool '%s': %s", cls.name, exc)
    return tools


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class AgentToolRegistry:
    """Tools by name; runs and audits them (CP-4.2.1, CP-4.2.7)."""

    def __init__(self, tools: Sequence[AgentTool] = ()) -> None:
        self._tools: dict[str, AgentTool] = {}
        self.audit_log: list[ToolExecution] = []
        for tool in tools:
            self.register(tool)

    @classmethod
    def default(cls, extra: Optional[Sequence[AgentTool]] = None) -> AgentToolRegistry:
        """The built-in tools, plus *extra* (default: the tools named in
        ``AGENT_EXTRA_TOOLS``)."""
        builtin: list[AgentTool] = [
            SearchTool(),
            RefineTool(),
            VerifyTool(),
            RecallTool(),
            ExpandTool(),
        ]
        return cls([*builtin, *(configured_tools() if extra is None else extra)])

    def register(self, tool: AgentTool) -> None:
        if not tool.name:
            raise ValueError("A tool needs a name")
        if tool.name in self._tools:
            raise ValueError(f"Tool '{tool.name}' is already registered")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[AgentTool]:
        return self._tools.get(name)

    @property
    def names(self) -> list[str]:
        return list(self._tools)

    def get_tool_descriptions(self) -> str:
        return "\n".join(f"- {t.name}: {t.description}" for t in self._tools.values())

    async def execute(
        self, name: str, params: dict[str, Any], state: AgentState, env: ResearchEnv
    ) -> ToolResult:
        """Run a tool; never raises. Every call is traced, logged and kept in
        ``audit_log``."""
        tool = self._tools.get(name)
        started_at = datetime.now(timezone.utc)
        started = time.perf_counter()
        with span(f"agent_tool:{name}", inputs={"params": params}) as step:
            if tool is None:
                result = ToolResult(
                    summary=f"Unknown tool '{name}'", error="unknown tool"
                )
            else:
                try:
                    result = await tool.run(params, state, env)
                except Exception as exc:
                    step.set_error(exc)
                    logger.exception("Agent tool '%s' failed", name)
                    result = ToolResult(
                        summary=f"{name} failed: {type(exc).__name__}",
                        error=str(exc) or type(exc).__name__,
                    )
            duration_ms = int((time.perf_counter() - started) * 1000)
            step.set_attr(results=result.results_count, duration_ms=duration_ms)
            step.set_output(summary=result.summary)
        record = ToolExecution(
            tool=name,
            params=params,
            started_at=started_at,
            duration_ms=duration_ms,
            results_count=result.results_count,
            summary=result.summary,
            error=result.error,
        )
        self.audit_log.append(record)
        logger.info(
            "agent_tool tool=%s session=%s duration_ms=%d results=%d params=%s summary=%s",
            name,
            state.session_id,
            duration_ms,
            result.results_count,
            params,
            result.summary,
        )
        return result
