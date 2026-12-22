"""CP-4.8.1: the agent test suite named in the roadmap.

Each test runs the real loop, coordinator, evaluator or fact-check over the
fakes in ``fakes.py`` (scripted model, fake sources). Two of the thirteen
live with the other proactive tests and keep their roadmap names there:
``test_proactive_finds_gaps`` and ``test_proactive_finds_stale``
(``tests/test_agents/test_proactive.py``).
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine

import app.agents.tools as agent_tools
import app.core.orchestrator as orchestrator_module
from app.agents.evaluator import SYNTHESIZE_ABOVE, AgentEvaluator
from app.agents.react_loop import SEARCH_ACTIONS, ReActLoop
from app.agents.specialists import FactCheckAgent
from app.agents.state import AgentEvent, AgentState
from app.agents.tools import AgentToolRegistry
from app.agents.trace import load_turn_trace, store_traces
from app.core.prompts import AGENT_INSUFFICIENT_DISCLAIMER
from app.db.models import Base, ResearchSession, ResearchTurn
from app.db.session import create_sessionmaker
from app.db.vector_store import VectorStore
from app.sources.search import safe_search
from tests.test_agents.fakes import (
    FakeAdapter,
    FakeAnalyzer,
    FakeIngestion,
    FakeMemory,
    FakeRetriever,
    FakeStore,
    FakeSynth,
    ScriptedLLM,
    chunk,
    env_for,
    hit,
    make_deps,
    make_env,
    make_state,
)
from tests.test_agents.test_coordinator import (
    COMPARE,
    PAPER,
    _adapters,
    _collect,
    _coordinator,
    _llm,
)

QUERY = "How does PostgreSQL MVCC work?"
RELEVANT = "PostgreSQL MVCC keeps old row versions; vacuum reclaims 40% of bloat."
OFF_TOPIC = "Gardening tips for planting tomatoes in spring."


def _loop(llm: Any = None, **kwargs: Any) -> ReActLoop:
    kwargs.setdefault("retriever", FakeRetriever())
    kwargs.setdefault("synthesizer", FakeSynth())
    return ReActLoop(
        registry=AgentToolRegistry.default(),
        evaluator=AgentEvaluator(llm),
        llm=llm,
        **kwargs,
    )


async def _run(loop: ReActLoop, state: AgentState, env) -> list[AgentEvent]:
    return [event async for event in loop.run(state, env)]


def _actions(events: list[AgentEvent]) -> list[str]:
    return [e.data["action"] for e in events if e.type == "action"]


def _tokens(events: list[AgentEvent]) -> list[str]:
    return [e.data["content"] for e in events if e.type == "token"]


def _three_sources(text: Any = RELEVANT, per_query: int = 3) -> list[FakeAdapter]:
    return [
        FakeAdapter(name, text=text, per_query=per_query)
        for name in ("wikipedia", "arxiv", "hackernews")
    ]


# --- ReAct loop -------------------------------------------------------------


async def test_react_loop_simple_query():
    """A simple question is answered in at most 3 iterations."""
    synth = FakeSynth()
    loop = _loop(
        query_analyzer=FakeAnalyzer(["postgresql mvcc row versions", "mvcc vacuum"]),
        synthesizer=synth,
    )
    state = make_state(QUERY)
    events = await _run(loop, state, make_env(_three_sources()))

    assert state.iteration <= 3
    assert state.confidence > SYNTHESIZE_ABOVE
    assert loop.stop_reason == "confident enough"
    assert not state.insufficient
    assert "".join(_tokens(events)) == "The answer [1]."
    assert len(synth.calls) == 1


async def test_react_loop_complex_query():
    """A many-sided question takes 4–6 iterations over several sources."""
    query = (
        "Compare how PostgreSQL MVCC and MySQL InnoDB handle concurrent writes, "
        "vacuum or purge, and long-running transactions"
    )
    sub_queries = [
        "postgresql mvcc concurrent writes",
        "innodb mvcc concurrent writes",
        "postgresql vacuum long transactions",
        "innodb purge long transactions",
    ]
    llm = ScriptedLLM(
        agent_reason=[
            {"action": "decompose", "reasoning": "Four separate aspects."},
            {
                "action": "search",
                "reasoning": "Papers and reference works first.",
                "params": {
                    "queries": sub_queries[:2],
                    "sources": ["wikipedia", "arxiv"],
                },
            },
            {
                "action": "search",
                "reasoning": "Operators' experience with vacuum and purge.",
                "params": {"queries": sub_queries[2:], "sources": ["hackernews"]},
            },
            {
                "action": "verify",
                "reasoning": "Check the vacuum claim.",
                "params": {"claim": "Long transactions stop vacuum reclaiming rows"},
            },
            {
                "action": "expand",
                "reasoning": "History list length explains InnoDB purge lag.",
                "params": {"topic": "innodb history list length"},
            },
            {"action": "synthesize", "reasoning": "Every aspect is covered."},
        ],
        # Middling until the last piece of evidence, so the loop keeps going.
        agent_evaluate=[
            {"confidence": 0.2, "addresses_question": True},
            {"confidence": 0.3, "addresses_question": True},
            {"confidence": 0.4, "addresses_question": True},
            {"confidence": 0.95, "addresses_question": True},
        ],
        agent_verify={"verdict": "supported", "note": "Docs agree."},
    )
    loop = _loop(llm, query_analyzer=FakeAnalyzer(sub_queries))
    state = make_state(query)
    events = await _run(loop, state, make_env(_three_sources()))

    assert 4 <= state.iteration <= 6
    assert _actions(events) == ["decompose", "search", "search", "verify", "expand"]
    searched_sources = set(state.sources_searched)
    assert searched_sources == {"wikipedia", "arxiv", "hackernews"}
    assert len(set(state.unique_queries())) >= 5
    assert state.confidence > SYNTHESIZE_ABOVE
    assert _tokens(events)  # it still answers


async def test_react_loop_refines_on_poor_results():
    """Off-topic results make the agent reword its search."""

    def text_for(query: str) -> str:
        return RELEVANT if "row versions" in query else OFF_TOPIC

    wiki = FakeAdapter("wikipedia", text=text_for, per_query=4)
    llm = ScriptedLLM(
        agent_reason=[
            {"action": "search", "params": {"queries": ["postgresql mvcc internals"]}},
            {
                "action": "refine",
                "reasoning": "Those results were about gardening; rewording.",
                "params": {
                    "failed_query": "postgresql mvcc internals",
                    "new_query": "postgresql mvcc row versions",
                },
            },
            {"action": "synthesize"},
        ],
        agent_evaluate=lambda prompt: {
            "confidence": 0.9 if "row versions" in prompt else 0.1,
            "addresses_question": "row versions" in prompt,
        },
    )
    state = make_state(QUERY)
    events = await _run(_loop(llm), state, make_env([wiki]))

    assert _actions(events)[:2] == ["search", "refine"]
    assert wiki.calls[:2] == [
        "postgresql mvcc internals",
        "postgresql mvcc row versions",
    ]
    search, refine = state.completed_steps[:2]
    assert search.results_count == 4  # plenty of results, all poor
    assert search.confidence_after < 0.4
    assert refine.confidence_after > search.confidence_after
    assert refine.step.params["new_query"] == "postgresql mvcc row versions"


async def test_react_loop_max_iterations():
    """At the iteration budget the agent answers even if unsatisfied."""
    wiki = FakeAdapter("wikipedia", text=OFF_TOPIC, per_query=2)
    synth = FakeSynth(("Partial ", "answer."))
    loop = _loop(synthesizer=synth)
    state = make_state(QUERY, max_iterations=3)
    events = await _run(loop, state, make_env([wiki]))

    assert state.iteration == 3
    assert loop.stop_reason == "iteration budget reached"
    assert state.confidence < 0.4 and state.insufficient
    assert synth.calls == [(QUERY, len(loop.relevant))]
    assert _tokens(events)[1:] == ["Partial ", "answer."]


# --- Coordinator ------------------------------------------------------------


async def test_coordinator_dispatches_multi_agent():
    """A comparison goes to the academic and practitioner agents."""
    deps = make_deps(_adapters(), llm=_llm("comparison"))
    coordinator = _coordinator(deps)
    events = await _collect(coordinator, make_state(COMPARE), env_for(deps))

    dispatch = next(e.data for e in events if e.data.get("action") == "dispatch")
    assert [a["agent"] for a in dispatch["agents"]] == [
        "academic",
        "practitioner",
        "factcheck",
    ]
    assert coordinator.mode == "multi"
    assert {"academic", "practitioner"} <= set(coordinator.outcomes)
    for agent in ("academic", "practitioner"):
        assert coordinator.outcomes[agent].findings.key_claims
        assert coordinator.outcomes[agent].steps


async def test_coordinator_simple_single_agent():
    """A simple question skips the team, so it does less work."""
    simple_adapters = _adapters()
    simple = make_deps(
        simple_adapters, llm=_llm("simple"), analyzer=FakeAnalyzer(["kafka log"])
    )
    single = _coordinator(simple)
    events = await _collect(single, make_state("What is Kafka?"), env_for(simple))

    team_adapters = _adapters()
    team_deps = make_deps(team_adapters, llm=_llm("comparison"))
    team = _coordinator(team_deps)
    await _collect(team, make_state(COMPARE), env_for(team_deps))

    assert single.mode == "single" and single.outcomes == {}
    assert {e.data.get("agent") for e in events if e.type == "thinking"} == {
        "coordinator"
    }
    assert not any(e.data.get("action") == "dispatch" for e in events)
    # Faster: fewer source searches and fewer agents than the team run.
    simple_searches = sum(len(a.calls) for a in simple_adapters)
    team_searches = sum(len(a.calls) for a in team_adapters)
    assert simple_searches < team_searches
    assert len(single.summary()["agents"]) < len(team.summary()["agents"])


# --- Fact-check -------------------------------------------------------------


async def test_factcheck_catches_contradiction():
    """Conflicting claims are checked; the wrong one is flagged for the answer."""
    slow_claim = "Kafka tops out at 10k messages per second."

    def judge(prompt: str) -> dict[str, Any]:
        academic = "(arxiv" in prompt or "(wikipedia" in prompt
        return {
            "confidence": 0.8,
            "addresses_question": True,
            "key_claims": [
                "Kafka sustains 2 million messages per second in benchmarks."
                if academic
                else slow_claim
            ],
        }

    def verdict(prompt: str) -> dict[str, Any]:
        if "10k messages" in prompt:
            return {
                "verdict": "contradicted",
                "note": "Benchmarks show 2 million per second.",
            }
        return {"verdict": "supported", "note": "Benchmarks agree."}

    synth = FakeSynth()
    deps = make_deps(
        _adapters(),
        llm=_llm(agent_evaluate=judge, agent_verify=verdict),
        synth=synth,
    )
    coordinator = _coordinator(deps)
    await _collect(coordinator, make_state(COMPARE), env_for(deps))

    check = coordinator.outcomes["factcheck"]
    verdicts = {v.claim: v.verdict for v in check.verifications}
    assert verdicts[slow_claim] == "contradicted"
    assert "supported" in verdicts.values()
    assert any(slow_claim[:40] in c for c in check.findings.contradictions_found)
    assert slow_claim not in check.findings.key_claims
    assert check.findings.confidence == 0.5  # one supported, one contradicted
    # The answer writer is told which claim the evidence contradicts.
    assert f'"{slow_claim}" was contradicted' in synth.notes[0]

    # On its own, the fact-check agent reports the same verdicts.
    alone = await FactCheckAgent().run(
        [("practitioner", slow_claim)],
        make_state(COMPARE, gathered_knowledge=[chunk("arxiv", PAPER)]),
        env_for(make_deps(_adapters(), llm=ScriptedLLM(agent_verify=verdict))),
        _ignore,
    )
    assert alone.findings.contradictions_found and alone.findings.confidence == 0.0


async def _ignore(_event: AgentEvent) -> None:
    return None


# --- Evaluator --------------------------------------------------------------


async def test_evaluator_confidence_increases():
    """Confidence grows as more, and more diverse, sources agree."""
    evaluator = AgentEvaluator()
    state = make_state(QUERY)
    scores = []
    for sources in (["wikipedia"], ["arxiv"], ["hackernews", "duckduckgo"]):
        for source in sources:
            for i in range(2):
                state.gathered_knowledge.append(
                    chunk(source, f"PostgreSQL MVCC keeps row versions ({source} {i}).")
                )
        state.record_search(sources[0], f"postgresql mvcc {len(scores)}")
        scores.append((await evaluator.evaluate(state)).confidence)
    assert scores[0] < scores[1] < scores[2]

    # The same amount of evidence from one source counts for less.
    one_source = make_state(QUERY)
    for i in range(8):
        one_source.gathered_knowledge.append(
            chunk("wikipedia", f"PostgreSQL MVCC keeps row versions ({i}).")
        )
    for i in range(3):
        one_source.record_search("wikipedia", f"postgresql mvcc {i}")
    assert (await evaluator.evaluate(one_source)).confidence < scores[-1]


async def test_evaluator_low_confidence_disclaimer():
    """A weakly supported answer opens with the limited-evidence note,
    from a single agent and from the team."""
    # Single agent: off-topic evidence until the budget runs out.
    state = make_state(QUERY, max_iterations=2)
    events = await _run(
        _loop(), state, make_env([FakeAdapter("wikipedia", text=OFF_TOPIC)])
    )
    assert state.insufficient
    note = AGENT_INSUFFICIENT_DISCLAIMER.format(confidence=state.confidence)
    assert _tokens(events)[0] == note
    assert "Limited evidence" in note and f"{state.confidence:.0%}" in note

    # Team: every claim contradicted and weak specialist judgements.
    deps = make_deps(
        _adapters(),
        llm=_llm(
            agent_evaluate={"confidence": 0.1, "addresses_question": True},
            agent_verify={"verdict": "contradicted", "note": "No."},
        ),
    )
    coordinator = _coordinator(deps)
    team_events = await _collect(coordinator, make_state(COMPARE), env_for(deps))
    assert coordinator.insufficient
    assert _tokens(team_events)[0] == AGENT_INSUFFICIENT_DISCLAIMER.format(
        confidence=coordinator.confidence
    )

    # Confident answers carry no note.
    confident = make_state(QUERY)
    confident_events = await _run(
        _loop(query_analyzer=FakeAnalyzer(["postgresql mvcc row versions"])),
        confident,
        make_env(_three_sources()),
    )
    assert not confident.insufficient
    assert not any("Limited evidence" in t for t in _tokens(confident_events))


# --- Traces -----------------------------------------------------------------


@pytest_asyncio.fixture
async def trace_db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'suite.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    sid, tid = uuid.uuid4(), uuid.uuid4()
    async with sm() as s:
        s.add(ResearchSession(id=sid, name="Suite"))
        await s.flush()
        s.add(ResearchTurn(id=tid, session_id=sid, query=COMPARE, answer="a"))
        await s.commit()
    yield SimpleNamespace(sm=sm, sid=sid, tid=tid)
    await engine.dispose()


async def test_trace_records_all_iterations(trace_db):
    """The stored trace holds every agent's reasoning and action, in order."""
    deps = make_deps(_adapters(), llm=_llm("comparison"))
    coordinator = _coordinator(deps)
    events = await _collect(
        coordinator, make_state(COMPARE, session_id=str(trace_db.sid)), env_for(deps)
    )

    saved = await store_traces(
        trace_db.sm,
        session_id=str(trace_db.sid),
        turn_id=str(trace_db.tid),
        rows=coordinator.trace_rows([]),
    )
    async with trace_db.sm() as s:
        trace = await load_turn_trace(s, session_id=trace_db.sid, turn_id=trace_db.tid)
    assert trace is not None and saved == len(trace.traces) == 4

    for agent_trace in trace.traces:
        agent = agent_trace.agent_type
        thinking = [
            e.data["reasoning"]
            for e in events
            if e.type == "thinking" and e.data.get("agent") == agent
        ]
        actions = [
            e.data["action"]
            for e in events
            if e.type == "action" and e.data.get("agent") == agent
        ]
        stored = agent_trace.iterations
        assert agent_trace.total_iterations == len(stored) >= 1
        assert [i.iteration for i in stored] == list(range(1, len(stored) + 1))
        # Every reasoning step the user saw is in the trace, in order.
        assert [i.reasoning for i in stored] == thinking, agent
        # Every action taken is in the trace (a final "synthesize" has none).
        taken = [i.action.type for i in stored if i.action.type != "synthesize"]
        assert taken == actions, agent
        for it in stored:
            assert it.result.summary
            assert 0.0 <= it.confidence_before <= 1.0
            assert 0.0 <= it.confidence_after <= 1.0


# --- Shared infrastructure ----------------------------------------------------


async def test_agent_reuses_infrastructure(monkeypatch):
    """Every tool works through the components the research pipeline uses:
    the shared source search, ingestion, the session's vector collection,
    knowledge recall, the query analyzer, retrieval and synthesis."""
    assert orchestrator_module.safe_search is safe_search
    assert agent_tools.safe_search is safe_search

    searches: list[tuple[str, str]] = []

    async def spy(adapter, query, max_results):
        searches.append((adapter.name, query))
        return await safe_search(adapter, query, max_results)

    monkeypatch.setattr(agent_tools, "safe_search", spy)

    adapters = _three_sources(per_query=2)
    analyzer = FakeAnalyzer(["postgresql mvcc row versions"])
    ingestion, store = FakeIngestion(), FakeStore()
    memory = FakeMemory([hit("old", "another-session")])
    retriever, synth = FakeRetriever(), FakeSynth()
    user_id = uuid.uuid4()
    llm = ScriptedLLM(
        agent_reason=[
            {"action": "decompose"},
            {
                "action": "search",
                "params": {"queries": ["postgresql mvcc row versions"]},
            },
            {
                "action": "refine",
                "params": {
                    "failed_query": "postgresql mvcc row versions",
                    "new_query": "mvcc tuple visibility",
                },
            },
            {"action": "verify", "params": {"claim": "Readers never block writers"}},
            {"action": "expand", "params": {"topic": "postgresql vacuum"}},
            {"action": "recall", "params": {"query": "mvcc"}},
            {"action": "synthesize"},
        ],
        agent_evaluate={"confidence": 0.2, "addresses_question": True},
        agent_verify={"verdict": "supported", "note": "ok"},
    )
    env = make_env(
        adapters,
        ingestion=ingestion,
        store=store,
        memory=memory,
        user_id=user_id,
        llm=llm,
    )
    state = make_state(QUERY, max_iterations=7)
    loop = _loop(llm, query_analyzer=analyzer, retriever=retriever, synthesizer=synth)
    await _run(loop, state, env)

    assert state.tools_used() == [
        "decompose",
        "search",
        "refine",
        "verify",
        "expand",
        "recall",
        "synthesize",
    ]
    # Sources are only ever searched through the shared safe_search.
    direct = sorted((a.name, q) for a in adapters for q in a.calls)
    assert direct == sorted(searches) and searches
    # Every batch of results went through ingestion into the session's collection.
    search_steps = [s for s in state.completed_steps if s.step.action in SEARCH_ACTIONS]
    assert len(ingestion.batches) == sum(1 for s in search_steps if s.results_count)
    collection = VectorStore.collection_name_for_session(state.session_id)
    assert store.upserts and {c for c, _ in store.upserts} == {collection}
    # Decompose, recall, the claim check, retrieval and the answer.
    assert analyzer.calls == [QUERY]
    assert memory.calls == [{"user_id": user_id, "query": "mvcc", "limit": 6}]
    assert len(llm.calls_for("agent_verify")) == 1
    assert len(retriever.calls) == 1 and retriever.calls[0]["session_id"] == (
        state.session_id
    )
    assert len(synth.calls) == 1
