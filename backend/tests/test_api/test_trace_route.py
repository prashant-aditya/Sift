"""The agent trace endpoint (CP-4.5.4): owners and shared viewers can read a
turn's trace; strangers and turns without one get 404."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.agents.trace import store_traces, trace_row
from app.api.routes.research import router as research_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.sharing import router as sharing_router
from app.db.models import ResearchTurn
from tests.test_api.conftest import auth, client_for

OWNER = auth("owner", email="owner@example.test")
VIEWER = auth("viewer", email="viewer@example.test")
STRANGER = auth("stranger")


def _events(body: str) -> list[dict]:
    events, name = [], None
    for line in body.splitlines():
        if line.startswith("event:"):
            name = line[6:].strip()
        elif line.startswith("data:") and name:
            events.append({"event": name, "data": json.loads(line[5:].strip())})
            name = None
    return events


@pytest.fixture()
async def app(make_app):
    return await make_app(
        research_router, sessions_router, sharing_router, pipeline=True
    )


async def _session_with_turn(c, make_app) -> tuple[str, str]:
    res = await c.post(
        "/api/v1/research", json={"query": "How does Raft work?"}, headers=OWNER
    )
    complete = next(e for e in _events(res.text) if e["event"] == "complete")
    sid = complete["data"]["session_id"]
    async with make_app.sessionmaker() as db:
        turn = (
            await db.execute(
                select(ResearchTurn).where(ResearchTurn.session_id == uuid.UUID(sid))
            )
        ).scalar_one()
    return sid, str(turn.id)


async def _store(make_app, sid: str, tid: str) -> None:
    rows = [
        trace_row(
            agent_type="coordinator",
            steps=[],
            duration_ms=900,
            confidence=0.82,
            tools_used=["dispatch"],
            citations=[],
            details={
                "mode": "multi",
                "route": "comparison",
                "reasoning": "Two approaches compared.",
                "dispatched": [{"agent": "academic", "reason": "papers"}],
            },
        ),
        trace_row(
            agent_type="academic",
            steps=[],
            duration_ms=700,
            confidence=0.8,
            tools_used=["search"],
            citations=[],
            details={"findings": {"key_claims": ["Raft is understandable."]}},
        ),
    ]
    await store_traces(make_app.sessionmaker, session_id=sid, turn_id=tid, rows=rows)


class TestTraceRoute:
    @pytest.mark.asyncio
    async def test_owner_reads_the_trace(self, app, make_app):
        async with client_for(app) as c:
            sid, tid = await _session_with_turn(c, make_app)
            await _store(make_app, sid, tid)
            res = await c.get(
                f"/api/v1/sessions/{sid}/turns/{tid}/trace", headers=OWNER
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["session_id"] == sid and body["turn_id"] == tid
            assert body["mode"] == "multi" and body["route"] == "comparison"
            assert body["agents_dispatched"] == [
                {"agent": "academic", "reason": "papers"}
            ]
            assert [t["agent_type"] for t in body["traces"]] == [
                "coordinator",
                "academic",
            ]
            session = (await c.get(f"/api/v1/sessions/{sid}", headers=OWNER)).json()
            assert [turn["has_trace"] for turn in session["turns"]] == [True]
            academic = body["traces"][1]
            assert academic["final_confidence"] == 0.8
            assert academic["findings"]["key_claims"] == ["Raft is understandable."]

    @pytest.mark.asyncio
    async def test_shared_viewers_can_read_it(self, app, make_app):
        async with client_for(app) as c:
            sid, tid = await _session_with_turn(c, make_app)
            await _store(make_app, sid, tid)
            link = (
                await c.post(
                    f"/api/v1/sessions/{sid}/share",
                    json={"role": "viewer"},
                    headers=OWNER,
                )
            ).json()
            await c.get(f"/api/v1/sessions/{sid}?share={link['token']}", headers=VIEWER)
            res = await c.get(
                f"/api/v1/sessions/{sid}/turns/{tid}/trace", headers=VIEWER
            )
            assert res.status_code == 200

    @pytest.mark.asyncio
    async def test_strangers_and_missing_traces_get_404(self, app, make_app):
        async with client_for(app) as c:
            sid, tid = await _session_with_turn(c, make_app)
            # Standard research runs no agent, so there is no trace yet.
            session = (await c.get(f"/api/v1/sessions/{sid}", headers=OWNER)).json()
            assert session["turns"][0]["has_trace"] is False
            none_yet = await c.get(
                f"/api/v1/sessions/{sid}/turns/{tid}/trace", headers=OWNER
            )
            assert none_yet.status_code == 404
            assert none_yet.json()["detail"] == "No agent trace for this answer"

            await _store(make_app, sid, tid)
            stranger = await c.get(
                f"/api/v1/sessions/{sid}/turns/{tid}/trace", headers=STRANGER
            )
            assert stranger.status_code == 404
            unknown = await c.get(
                f"/api/v1/sessions/{sid}/turns/{uuid.uuid4()}/trace", headers=OWNER
            )
            assert unknown.status_code == 404
            signed_out = await c.get(f"/api/v1/sessions/{sid}/turns/{tid}/trace")
            assert signed_out.status_code in (401, 403)
