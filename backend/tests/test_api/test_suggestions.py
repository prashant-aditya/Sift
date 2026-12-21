"""Suggestions API (CP-4.6.3, CP-4.7.1–CP-4.7.3): listing with reasoning,
running a suggestion as research tagged ``proactive``, the notifications
around it, and the dismiss / refresh extras."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy import select

from app.agents import trending
from app.agents.proactive import EXECUTED, PENDING
from app.api.routes.suggestions import router as suggestions_router
from app.db.models import (
    KnowledgeEntity,
    Notification,
    ResearchSession,
    ResearchSuggestion,
    User,
)
from app.notifications import PROACTIVE_RESEARCH, add_notification
from tests.test_api.conftest import auth, client_for

KEYS = {
    "id",
    "type",
    "title",
    "reasoning",
    "suggested_query",
    "status",
    "entities",
    "source_url",
    "session_id",
    "created_at",
    "executed_at",
}


@pytest.fixture(autouse=True)
def _no_front_page(monkeypatch: pytest.MonkeyPatch):
    async def nothing() -> list:
        return []

    monkeypatch.setattr(trending, "fetch_trending", nothing)


@pytest.fixture()
async def app(make_app):
    return await make_app(suggestions_router, pipeline=True)


def _parse_sse(body: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    name: str | None = None
    data: list[str] = []
    for line in body.split("\n"):
        line = line.rstrip("\r")
        if line.startswith("event:"):
            name = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data.append(line[len("data:") :].strip())
        elif line == "":
            if name is not None and data:
                events.append({"event": name, "data": json.loads("\n".join(data))})
            name, data = None, []
    return events


async def _user(sm, sub: str) -> uuid.UUID:
    async with sm() as s:
        existing = (
            await s.execute(select(User).where(User.external_id == sub))
        ).scalar_one_or_none()
        if existing:
            return existing.id
        user = User(id=uuid.uuid4(), external_id=sub)
        s.add(user)
        await s.commit()
        return user.id


async def _suggest(
    sm,
    user_id,
    title: str,
    *,
    kind: str = "knowledge_gap",
    rank: int = 0,
    minutes_ago: int = 0,
    status: str = PENDING,
    details: dict | None = None,
) -> uuid.UUID:
    now = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    async with sm() as s:
        row = ResearchSuggestion(
            id=uuid.uuid4(),
            user_id=user_id,
            type=kind,
            title=title,
            reasoning=f"Why: {title}",
            suggested_query=f"Query about {title}",
            status=status,
            dedupe_key=f"{kind}:{title}",
            rank=rank,
            details=details if details is not None else {"entities": [title]},
            created_at=now,
            updated_at=now,
        )
        s.add(row)
        await s.commit()
        return row.id


class TestListing:
    @pytest.mark.asyncio
    async def test_pending_newest_run_first_then_by_rank(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        older = await _suggest(sm, alice, "older run", minutes_ago=60)
        second = await _suggest(sm, alice, "second", rank=1)
        first = await _suggest(
            sm,
            alice,
            "first",
            kind="trending",
            rank=0,
            details={"entities": ["rust"], "story_url": "https://rust"},
        )
        await _suggest(sm, alice, "done", status=EXECUTED)
        bob = await _user(sm, "bob")
        await _suggest(sm, bob, "not yours")

        async with client_for(app) as c:
            res = await c.get("/api/v1/suggestions", headers=auth("alice"))
        assert res.status_code == 200
        body = res.json()
        assert [s["id"] for s in body] == [str(first), str(second), str(older)]
        assert set(body[0]) == KEYS
        assert body[0]["type"] == "trending"
        assert body[0]["entities"] == ["rust"]
        assert body[0]["source_url"] == "https://rust"
        assert body[0]["reasoning"] == "Why: first"
        assert body[1]["source_url"] is None

    @pytest.mark.asyncio
    async def test_status_filter(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        await _suggest(sm, alice, "open")
        await _suggest(sm, alice, "done", status=EXECUTED)
        async with client_for(app) as c:
            done = await c.get(
                "/api/v1/suggestions?status=executed", headers=auth("alice")
            )
            every = await c.get("/api/v1/suggestions?status=all", headers=auth("alice"))
            bad = await c.get("/api/v1/suggestions?status=nope", headers=auth("alice"))
        assert [s["title"] for s in done.json()] == ["done"]
        assert {s["title"] for s in every.json()} == {"open", "done"}
        assert bad.status_code == 422

    @pytest.mark.asyncio
    async def test_needs_sign_in(self, app):
        async with client_for(app) as c:
            assert (await c.get("/api/v1/suggestions")).status_code == 401
            assert (
                await c.post(f"/api/v1/suggestions/{uuid.uuid4()}/execute")
            ).status_code == 401


class TestDismissAndRefresh:
    @pytest.mark.asyncio
    async def test_dismiss_hides_it_and_only_the_owner_can(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        sid = await _suggest(sm, alice, "raft")
        async with client_for(app) as c:
            other = await c.post(
                f"/api/v1/suggestions/{sid}/dismiss", headers=auth("bob")
            )
            mine = await c.post(
                f"/api/v1/suggestions/{sid}/dismiss", headers=auth("alice")
            )
            listed = await c.get("/api/v1/suggestions", headers=auth("alice"))
        assert other.status_code == 404
        assert mine.status_code == 204
        assert listed.json() == []

    @pytest.mark.asyncio
    async def test_refresh_analyses_the_graph_now_without_a_notification(
        self, app, make_app
    ):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        async with sm() as s:
            s.add(
                KnowledgeEntity(
                    id=uuid.uuid4(),
                    user_id=alice,
                    name="raft",
                    type="algorithm",
                    mention_count=3,
                )
            )
            await s.commit()
        async with client_for(app) as c:
            res = await c.post("/api/v1/suggestions/refresh", headers=auth("alice"))
        assert res.status_code == 200
        [suggestion] = res.json()
        assert suggestion["title"] == "Explore raft"
        assert suggestion["type"] == "knowledge_gap"
        async with sm() as s:
            assert (await s.execute(select(Notification))).scalars().all() == []


class TestExecute:
    @pytest.mark.asyncio
    async def test_runs_the_query_tags_the_session_and_notifies(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        sid = await _suggest(sm, alice, "raft")
        async with sm() as s:
            add_notification(
                s,
                user_id=alice,
                type=PROACTIVE_RESEARCH,
                title="New research suggestion: raft",
                suggestion_id=sid,
                suggestion_query="Query about raft",
            )
            await s.commit()

        async with client_for(app) as c:
            res = await c.post(
                f"/api/v1/suggestions/{sid}/execute",
                headers=auth("alice"),
                json={"depth": "quick", "sources": ["fake"]},
            )
        assert res.status_code == 200
        events = _parse_sse(res.text)
        names = [e["event"] for e in events]
        assert "token" in names and names[-1] == "complete"
        session_id = uuid.UUID(events[-1]["data"]["session_id"])

        async with sm() as s:
            session = await s.get(ResearchSession, session_id)
            assert session is not None and session.user_id == alice
            assert session.tags == ["proactive"]
            assert session.name == "raft"  # the suggestion's title
            row = await s.get(ResearchSuggestion, sid)
            assert row.status == EXECUTED
            assert row.session_id == session_id and row.executed_at is not None
            notes = (
                (
                    await s.execute(
                        select(Notification).order_by(Notification.created_at)
                    )
                )
                .scalars()
                .all()
            )
        assert [n.is_read for n in notes] == [True, False]
        done = notes[1]
        assert done.type == "proactive_research"
        assert done.title == "Suggested research is ready: raft"
        assert done.body == "Saved to your library with 1 cited source."
        assert done.session_id == session_id

        # Executed suggestions leave the pending list.
        async with client_for(app) as c:
            listed = await c.get("/api/v1/suggestions", headers=auth("alice"))
        assert listed.json() == []

    @pytest.mark.asyncio
    async def test_a_failed_run_leaves_the_suggestion_pending(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        sid = await _suggest(sm, alice, "raft")

        class _Broken:
            async def synthesize(self, *_a, **_kw):
                raise RuntimeError("model unavailable")
                yield ""  # pragma: no cover

        app.state.synthesizer = _Broken()
        async with client_for(app) as c:
            res = await c.post(
                f"/api/v1/suggestions/{sid}/execute", headers=auth("alice")
            )
        assert "error" in [e["event"] for e in _parse_sse(res.text)]
        async with sm() as s:
            assert (await s.get(ResearchSuggestion, sid)).status == PENDING
            assert (await s.execute(select(Notification))).scalars().all() == []

    @pytest.mark.asyncio
    async def test_someone_elses_suggestion_is_not_found(self, app, make_app):
        sm = make_app.sessionmaker
        alice = await _user(sm, "alice")
        sid = await _suggest(sm, alice, "raft")
        async with client_for(app) as c:
            res = await c.post(
                f"/api/v1/suggestions/{sid}/execute", headers=auth("bob")
            )
            missing = await c.post(
                f"/api/v1/suggestions/{uuid.uuid4()}/execute", headers=auth("alice")
            )
        assert res.status_code == 404 and missing.status_code == 404
