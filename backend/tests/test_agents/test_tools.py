"""CP-4.2.x: the agent's tools, the research environment and the registry."""

from __future__ import annotations

import logging
from uuid import uuid4

import pytest

from app.agents.state import AGENT_EXPANDED_TAG, AgentState, VerificationResult
from app.agents.tools import (
    AgentTool,
    AgentToolRegistry,
    ExpandTool,
    RecallTool,
    RefineTool,
    SearchTool,
    ToolResult,
    VerifyTool,
    broader_query,
)
from app.db.vector_store import VectorStore
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeIngestion,
    FakeMemory,
    FakeStore,
    ScriptedLLM,
    chunk,
    hit,
    make_env,
    make_state,
)

LONG_QUERY = (
    "How does PostgreSQL MVCC handle concurrent updates under heavy write load?"
)


async def _fold(state: AgentState, result: ToolResult) -> None:
    """What the loop does with a tool result (enough for these tests)."""
    state.gathered_knowledge.extend(result.chunks)
    for source, query in result.searched:
        state.record_search(source, query)


# ---------------------------------------------------------------------------
# Registry (CP-4.2.1, CP-4.2.7)
# ---------------------------------------------------------------------------


class _Boom(AgentTool):
    name = "boom"
    description = "always fails"

    async def run(self, params, state, env):
        raise ValueError("kaboom")


class TestRegistry:
    def test_default_registry_has_the_five_tools(self):
        registry = AgentToolRegistry.default()
        assert registry.names == ["search", "refine", "verify", "recall", "expand"]
        assert isinstance(registry.get("verify"), VerifyTool)
        assert registry.get("nope") is None

    def test_describes_every_tool_for_the_prompt(self):
        text = AgentToolRegistry.default().get_tool_descriptions()
        for name in ("search", "refine", "verify", "recall", "expand"):
            assert f"- {name}: " in text
        assert '"queries"' in text and '"claim"' in text

    def test_rejects_duplicate_and_nameless_tools(self):
        registry = AgentToolRegistry([SearchTool()])
        with pytest.raises(ValueError, match="already registered"):
            registry.register(SearchTool())
        nameless = _Boom()
        nameless.name = ""
        with pytest.raises(ValueError, match="needs a name"):
            registry.register(nameless)

    async def test_a_failing_tool_never_raises_and_is_audited(self, caplog):
        registry = AgentToolRegistry([_Boom()])
        env = make_env([FakeAdapter("wikipedia")])
        with caplog.at_level(logging.INFO, logger="app.agents.tools"):
            result = await registry.execute("boom", {"x": 1}, make_state(), env)
        assert result.error == "kaboom"
        assert result.summary == "boom failed: ValueError"
        [record] = registry.audit_log
        assert record.tool == "boom" and record.params == {"x": 1}
        assert record.error == "kaboom" and record.duration_ms >= 0
        assert any("agent_tool tool=boom" in r.getMessage() for r in caplog.records)

    async def test_an_unknown_tool_is_an_error_result(self):
        registry = AgentToolRegistry.default()
        env = make_env([FakeAdapter("wikipedia")])
        result = await registry.execute("teleport", {}, make_state(), env)
        assert result.error == "unknown tool"
        assert registry.audit_log[-1].tool == "teleport"

    async def test_every_run_is_logged_with_its_timing(self, caplog):
        registry = AgentToolRegistry.default()
        env = make_env([FakeAdapter("wikipedia")])
        with caplog.at_level(logging.INFO, logger="app.agents.tools"):
            result = await registry.execute(
                "search", {"queries": ["postgresql mvcc"]}, make_state(), env
            )
        assert result.results_count == 2
        [record] = registry.audit_log
        assert record.results_count == 2 and record.summary == result.summary
        [line] = [
            r.getMessage() for r in caplog.records if "agent_tool" in r.getMessage()
        ]
        assert "tool=search" in line and "duration_ms=" in line and "results=2" in line


# ---------------------------------------------------------------------------
# ResearchEnv
# ---------------------------------------------------------------------------


class TestResearchEnv:
    def test_uses_the_users_sources_when_they_are_available(self):
        env = make_env(
            [FakeAdapter("wikipedia"), FakeAdapter("arxiv")], allowed=["arxiv"]
        )
        assert env.available_sources() == ["arxiv"]

    def test_falls_back_to_every_source_when_none_of_the_users_exist(self):
        env = make_env(
            [FakeAdapter("wikipedia"), FakeAdapter("arxiv")], allowed=["reddit"]
        )
        assert env.available_sources() == ["wikipedia", "arxiv"]

    def test_pick_prefers_requested_then_preferred_then_all(self):
        env = make_env([FakeAdapter("wikipedia"), FakeAdapter("arxiv")])
        assert [a.name for a in env.pick(["ARXIV", "reddit"])] == ["arxiv"]
        assert [a.name for a in env.pick(["reddit"], prefer=["wikipedia"])] == [
            "wikipedia"
        ]
        assert [a.name for a in env.pick(None)] == ["wikipedia", "arxiv"]

    async def test_search_skips_pairs_already_run_and_known_urls(self):
        wiki = FakeAdapter("wikipedia")
        env = make_env([wiki])
        state = make_state()
        first, partial = await env.search([wiki], ["postgresql mvcc"], state=state)
        assert len(first) == 2 and partial.searched == [
            ("wikipedia", "postgresql mvcc")
        ]
        await _fold(state, ToolResult(summary="", searched=partial.searched))

        again, partial = await env.search([wiki], ["PostgreSQL MVCC"], state=state)
        assert again == [] and partial.searched == []
        assert wiki.calls == ["postgresql mvcc"]

    async def test_drops_results_the_agent_already_has(self):
        wiki = FakeAdapter("wikipedia")
        env = make_env([wiki])
        preview, _ = await env.search([wiki], ["mvcc internals"], state=make_state())
        state = make_state()
        state.gathered_knowledge.append(chunk(url=preview[0].url))
        fresh, partial = await env.search([wiki], ["mvcc internals"], state=state)
        assert [r.url for r in fresh] == [preview[1].url]
        assert partial.source_stats["wikipedia"]["results"] == 2

    async def test_keeps_running_totals_and_errors_per_source(self):
        wiki = FakeAdapter("wikipedia")
        broken = FakeAdapter("arxiv", error="rate limited (HTTP 429)")
        env = make_env([wiki, broken])
        state = make_state()
        _, partial = await env.search([wiki, broken], ["a b", "c d"], state=state)
        assert partial.source_stats["wikipedia"]["results"] == 4
        assert partial.source_stats["arxiv"]["error"] == "rate limited (HTTP 429)"
        assert env.errors == ["arxiv: rate limited (HTTP 429)"]
        _, _ = await env.search([wiki], ["e f"], state=state)
        assert env.source_stats["wikipedia"]["results"] == 6
        assert env.results_total == 6

    async def test_a_source_that_recovers_clears_its_error(self):
        flaky = FakeAdapter("arxiv", error="timed out")
        env = make_env([flaky])
        state = make_state()
        await env.search([flaky], ["a b"], state=state)
        assert env.source_stats["arxiv"]["error"] == "timed out"
        flaky._error = None
        await env.search([flaky], ["c d"], state=state)
        assert env.source_stats["arxiv"] == {
            "results": 2,
            "latency_ms": env.source_stats["arxiv"]["latency_ms"],
            "error": None,
        }

    async def test_ingest_stores_chunks_in_the_session_collection(self):
        store = FakeStore()
        env = make_env([FakeAdapter("wikipedia")], store=store)
        results, _ = await env.search(
            env.available_adapters(), ["postgresql mvcc"], state=make_state()
        )
        chunks = await env.ingest(results)
        assert len(chunks) == 2
        assert store.upserts == [
            (VectorStore.collection_name_for_session(env.session_id), 2)
        ]
        assert await env.ingest([]) == []

    async def test_a_storage_failure_still_returns_the_chunks(self):
        env = make_env([FakeAdapter("wikipedia")], store=FakeStore(fail=True))
        results, _ = await env.search(
            env.available_adapters(), ["postgresql mvcc"], state=make_state()
        )
        assert len(await env.ingest(results)) == 2


# ---------------------------------------------------------------------------
# Search and refine (CP-4.2.2, CP-4.2.3)
# ---------------------------------------------------------------------------


class TestSearchTool:
    async def test_searches_the_given_queries_on_the_given_sources(self):
        wiki, arxiv = FakeAdapter("wikipedia"), FakeAdapter("arxiv")
        env = make_env([wiki, arxiv])
        result = await SearchTool().run(
            {"queries": ["mvcc vacuum", "mvcc vacuum"], "sources": ["arxiv"]},
            make_state(),
            env,
        )
        assert arxiv.calls == ["mvcc vacuum"] and wiki.calls == []
        assert result.results_count == 2 and len(result.chunks) == 2
        assert result.summary == "Searched: 2 new results (2 passages) from arxiv"
        assert len(result.source_urls) == 2

    async def test_defaults_to_sub_questions_not_searched_yet(self):
        wiki = FakeAdapter("wikipedia")
        state = make_state(sub_queries_generated=["mvcc basics", "mvcc vacuum"])
        state.record_search("wikipedia", "mvcc basics")
        await SearchTool().run({}, state, make_env([wiki]))
        assert wiki.calls == ["mvcc vacuum"]

    async def test_defaults_to_the_question_without_sub_questions(self):
        wiki = FakeAdapter("wikipedia")
        await SearchTool().run({"queries": "  "}, make_state(), make_env([wiki]))
        assert wiki.calls == ["How does PostgreSQL MVCC work?"]

    async def test_caps_queries_per_action(self):
        wiki = FakeAdapter("wikipedia")
        await SearchTool().run(
            {"queries": [f"q{i} topic" for i in range(9)]},
            make_state(),
            make_env([wiki]),
        )
        assert len(wiki.calls) == 4

    async def test_reports_when_everything_was_searched_already(self):
        wiki = FakeAdapter("wikipedia")
        state = make_state()
        state.record_search("wikipedia", "mvcc")
        result = await SearchTool().run({"queries": ["mvcc"]}, state, make_env([wiki]))
        assert result.summary.startswith("Already searched") and wiki.calls == []

    async def test_names_failed_sources_in_the_summary(self):
        env = make_env(
            [FakeAdapter("wikipedia"), FakeAdapter("arxiv", error="blocked (HTTP 403)")]
        )
        result = await SearchTool().run({"queries": ["mvcc"]}, make_state(), env)
        assert result.summary.endswith("from wikipedia; failed: arxiv")
        assert result.errors == ["arxiv: blocked (HTTP 403)"]

    async def test_a_crashing_source_is_an_error_not_an_exception(self):
        env = make_env([FakeAdapter("wikipedia", crash=True)])
        result = await SearchTool().run({"queries": ["mvcc"]}, make_state(), env)
        assert result.results_count == 0
        assert result.errors == ["wikipedia: adapter crashed"]


class TestRefineTool:
    def test_broader_query(self):
        assert broader_query(LONG_QUERY) == "postgresql mvcc concurrent"
        assert broader_query("postgresql mvcc") == "postgresql"
        assert broader_query("mvcc") == "mvcc"

    async def test_runs_the_new_query_on_the_failed_querys_sources(self):
        wiki, arxiv = FakeAdapter("wikipedia"), FakeAdapter("arxiv")
        state = make_state(LONG_QUERY)
        state.record_search("arxiv", LONG_QUERY)
        result = await RefineTool().run(
            {"failed_query": LONG_QUERY, "new_query": "postgres mvcc concurrency"},
            state,
            make_env([wiki, arxiv]),
        )
        assert arxiv.calls == ["postgres mvcc concurrency"] and wiki.calls == []
        assert result.summary.startswith('Refined to "postgres mvcc concurrency"')

    async def test_shortens_the_failed_query_when_no_new_one_is_given(self):
        wiki = FakeAdapter("wikipedia")
        state = make_state(LONG_QUERY)
        await RefineTool().run({"failed_query": LONG_QUERY}, state, make_env([wiki]))
        assert wiki.calls == ["postgresql mvcc concurrent"]

    async def test_does_not_repeat_a_search(self):
        wiki = FakeAdapter("wikipedia")
        state = make_state()
        state.record_search("wikipedia", "mvcc snapshots")
        result = await RefineTool().run(
            {"new_query": "mvcc snapshots"}, state, make_env([wiki])
        )
        assert result.summary == 'Already searched "mvcc snapshots" on these sources'


# ---------------------------------------------------------------------------
# Verify (CP-4.2.4)
# ---------------------------------------------------------------------------

CLAIM = "PostgreSQL MVCC readers never block writers"


class TestVerifyTool:
    async def test_needs_a_claim(self):
        result = await VerifyTool().run({}, make_state(), make_env([FakeAdapter("a")]))
        assert result.error == "missing claim"

    async def test_checks_against_primary_leaning_sources(self):
        wiki = FakeAdapter(
            "wikipedia", text="In PostgreSQL MVCC readers never block writers."
        )
        hn = FakeAdapter("hackernews")
        llm = ScriptedLLM(
            agent_verify={
                "verdict": "supported",
                "evidence": [2, 1, 9, "x"],
                "note": "Docs say so",
            }
        )
        env = make_env([hn, wiki], llm=llm)
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert hn.calls == [] and len(wiki.calls) == 1
        assert result.verification == VerificationResult(
            claim=CLAIM,
            verdict="supported",
            note="Docs say so",
            evidence_urls=[result.chunks[1].source_url, result.chunks[0].source_url],
        )
        assert result.summary.startswith(f'Claim supported: "{CLAIM}"')
        [call] = llm.calls_for("agent_verify")
        assert call["temperature"] == 0.0 and CLAIM in call["prompt"]

    async def test_reports_contradictions(self):
        llm = ScriptedLLM(agent_verify={"verdict": "contradicted", "evidence": [1]})
        env = make_env([FakeAdapter("wikipedia")], llm=llm)
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "contradicted"

    async def test_an_odd_verdict_is_unclear(self):
        llm = ScriptedLLM(agent_verify={"verdict": "probably"})
        env = make_env([FakeAdapter("wikipedia")], llm=llm)
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "unclear"
        assert result.verification.evidence_urls  # falls back to every passage

    @pytest.mark.parametrize("reply", [None, RuntimeError("model down")])
    async def test_a_failed_check_is_unclear(self, reply):
        env = make_env([FakeAdapter("wikipedia")], llm=ScriptedLLM(agent_verify=reply))
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "unclear"
        assert result.verification.note == "The check failed"

    async def test_without_a_model_only_a_keyword_check(self):
        env = make_env(
            [
                FakeAdapter(
                    "wikipedia", text="PostgreSQL MVCC: readers never block writers."
                )
            ]
        )
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "supported"
        assert result.verification.note == "Keyword check only"

        env = make_env([FakeAdapter("wikipedia", text="Unrelated text.")])
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "unclear"

    async def test_no_evidence_is_unclear(self):
        env = make_env([FakeAdapter("wikipedia", per_query=0)], llm=ScriptedLLM())
        result = await VerifyTool().run({"claim": CLAIM}, make_state(), env)
        assert result.verification.verdict == "unclear"
        assert result.verification.note == "No evidence found for this claim"

    async def test_uses_evidence_already_gathered(self):
        state = make_state()
        state.gathered_knowledge = [
            chunk("arxiv", "Readers never block writers under PostgreSQL MVCC.")
        ]
        env = make_env([FakeAdapter("wikipedia", per_query=0)])
        result = await VerifyTool().run({"claim": CLAIM}, state, env)
        assert result.verification.verdict == "supported"
        assert result.verification.evidence_urls == [
            state.gathered_knowledge[0].source_url
        ]


# ---------------------------------------------------------------------------
# Recall (CP-4.2.5) and expand (CP-4.2.6)
# ---------------------------------------------------------------------------


class TestRecallTool:
    async def test_needs_a_signed_in_user(self):
        env = make_env([FakeAdapter("wikipedia")], memory=FakeMemory([]))
        result = await RecallTool().run({}, make_state(), env)
        assert result.summary == "No past research to recall (not signed in)"

    async def test_turns_past_passages_into_evidence(self):
        state = make_state()
        state.gathered_knowledge = [chunk(chunk_id="recall:known")]
        memory = FakeMemory(
            [
                hit("old1", "other-session", name="MVCC deep dive"),
                hit("old2", state.session_id),  # this session: already evidence
                hit("known", "other-session"),  # already recalled
            ]
        )
        user_id = uuid4()
        env = make_env([FakeAdapter("wikipedia")], memory=memory, user_id=user_id)
        result = await RecallTool().run({"query": "mvcc"}, state, env)
        assert [c.chunk_id for c in result.chunks] == ["recall:old1"]
        assert result.recalled == 1 and result.results_count == 1
        assert result.summary == 'Recalled 1 passages for "mvcc" from: MVCC deep dive'
        assert memory.calls == [{"user_id": user_id, "query": "mvcc", "limit": 6}]

    async def test_defaults_to_the_question(self):
        memory = FakeMemory([])
        env = make_env([FakeAdapter("w")], memory=memory, user_id=uuid4())
        await RecallTool().run({}, make_state(), env)
        assert memory.calls[0]["query"] == "How does PostgreSQL MVCC work?"


class TestExpandTool:
    async def test_needs_a_topic(self):
        result = await ExpandTool().run({}, make_state(), make_env([FakeAdapter("a")]))
        assert result.error == "missing topic"

    async def test_tags_what_it_finds(self):
        ingestion = FakeIngestion()
        env = make_env([FakeAdapter("wikipedia")], ingestion=ingestion)
        result = await ExpandTool().run(
            {"topic": "postgresql vacuum"}, make_state(), env
        )
        assert result.tags == [AGENT_EXPANDED_TAG]
        assert result.summary.startswith('Expanded into "postgresql vacuum"')
        [batch] = ingestion.batches
        assert all(r.metadata["tags"] == [AGENT_EXPANDED_TAG] for r in batch)
