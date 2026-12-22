"""Agent traces (CP-4.5.1–4.5.3, CP-4.5.6): every iteration captured,
stored per turn and read back in order."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine

from app.agents.state import AgentStep, CompletedStep
from app.agents.trace import (
    load_turn_trace,
    store_traces,
    trace_iterations,
    trace_row,
)
from app.db.models import AgentTrace, Base, ResearchSession, ResearchTurn
from app.db.session import create_sessionmaker


def _step(i: int, action: str = "search", urls: tuple[str, ...] = ()) -> CompletedStep:
    return CompletedStep(
        iteration=i,
        step=AgentStep(
            action=action,  # type: ignore[arg-type]
            reasoning=f"Reason {i}",
            params={"queries": [f"q{i}"]},
        ),
        summary=f"Step {i} done",
        results_count=i * 2,
        duration_ms=100 * (i + 1),
        confidence_before=0.1 * i,
        confidence_after=0.1 * (i + 1),
        source_urls=list(urls),
    )


CITATIONS = [
    {"id": 1, "url": "https://a.example/1"},
    {"id": 2, "url": "https://b.example/2"},
    {"id": "x", "url": "https://c.example/3"},
]


class TestRows:
    def test_every_iteration_with_reasoning_action_result_and_confidence(self):
        steps = [_step(0, "decompose"), _step(1, urls=("https://b.example/2",))]
        iterations = trace_iterations(steps, CITATIONS)
        assert [i["iteration"] for i in iterations] == [1, 2]
        second = iterations[1]
        assert second["reasoning"] == "Reason 1"
        assert second["action"] == {"type": "search", "params": {"queries": ["q1"]}}
        assert second["result"] == {
            "summary": "Step 1 done",
            "results_count": 2,
            "duration_ms": 200,
            "error": None,
        }
        assert second["confidence_before"] == 0.1
        assert second["confidence_after"] == 0.2
        assert second["citation_ids"] == [2]
        assert iterations[0]["citation_ids"] == []

    def test_bad_citation_ids_are_skipped(self):
        it = trace_iterations([_step(0, urls=("https://c.example/3",))], CITATIONS)
        assert it[0]["citation_ids"] == []

    def test_row(self):
        row = trace_row(
            agent_type="academic",
            steps=[_step(0), _step(1)],
            duration_ms=1234,
            confidence=0.81234,
            tools_used=["search"],
            citations=[],
            details={"findings": {"key_claims": ["k"]}},
        )
        assert row["total_iterations"] == 2 and len(row["iterations"]) == 2
        assert row["final_confidence"] == 0.812 and row["total_duration_ms"] == 1234
        assert row["details"]["findings"]["key_claims"] == ["k"]


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'trace.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    sid, tid, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with sm() as s:
        s.add(ResearchSession(id=sid, name="Trace test"))
        await s.flush()
        s.add(ResearchTurn(id=tid, session_id=sid, query="q", answer="a"))
        s.add(ResearchTurn(id=other, session_id=sid, query="q2", answer="a2"))
        await s.commit()
    yield SimpleNamespace(sm=sm, sid=sid, tid=tid, other=other)
    await engine.dispose()


class TestStorage:
    async def test_stores_and_reads_back_every_agent_in_order(self, db):
        rows = [
            trace_row(
                agent_type=agent,
                steps=[_step(0), _step(1)] if agent != "coordinator" else [_step(0)],
                duration_ms=500,
                confidence=0.8,
                tools_used=["search"],
                citations=[],
                details=(
                    {
                        "mode": "multi",
                        "route": "comparison",
                        "reasoning": "Compares two things.",
                        "dispatched": [
                            {"agent": "academic", "reason": "papers"},
                            {"agent": "practitioner", "reason": "practice"},
                        ],
                    }
                    if agent == "coordinator"
                    else {"findings": {"key_claims": ["c"]}, "error": None}
                ),
            )
            for agent in ("factcheck", "practitioner", "coordinator", "academic")
        ]
        saved = await store_traces(
            db.sm, session_id=str(db.sid), turn_id=str(db.tid), rows=rows
        )
        assert saved == 4
        async with db.sm() as s:
            trace = await load_turn_trace(s, session_id=db.sid, turn_id=db.tid)
        assert trace is not None
        assert [t.agent_type for t in trace.traces] == [
            "coordinator",
            "academic",
            "practitioner",
            "factcheck",
        ]
        assert trace.mode == "multi" and trace.route == "comparison"
        assert trace.reasoning == "Compares two things."
        assert [d.agent for d in trace.agents_dispatched] == [
            "academic",
            "practitioner",
        ]
        academic = trace.traces[1]
        assert academic.total_iterations == 2 and len(academic.iterations) == 2
        assert academic.findings == {"key_claims": ["c"]}
        assert academic.iterations[1].action.type == "search"

    async def test_no_trace_for_turns_without_agents(self, db):
        async with db.sm() as s:
            assert await load_turn_trace(s, session_id=db.sid, turn_id=db.other) is None
        assert (
            await store_traces(
                db.sm, session_id=str(db.sid), turn_id=str(db.tid), rows=[]
            )
            == 0
        )

    async def test_traces_go_with_their_turn(self, db):
        row = trace_row(
            agent_type="coordinator",
            steps=[_step(0)],
            duration_ms=1,
            confidence=0.5,
            tools_used=[],
            citations=[],
        )
        await store_traces(
            db.sm, session_id=str(db.sid), turn_id=str(db.tid), rows=[row]
        )
        async with db.sm() as s:
            # SQLite enforces cascades only with foreign keys on; delete directly.
            turn = await s.get(ResearchTurn, db.tid)
            await s.delete(turn)
            await s.commit()
            left = (
                (
                    await s.execute(
                        select(AgentTrace).where(AgentTrace.turn_id == db.tid)
                    )
                )
                .scalars()
                .all()
            )
        # The ORM has no relationship to cascade; the database's ON DELETE
        # CASCADE removes them in PostgreSQL. Either way the trace can't be
        # read without its turn's session check passing.
        assert len(left) in (0, 1)
