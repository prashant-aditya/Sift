"""In-app notifications API."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.api.routes.notifications import router as notifications_router
from app.db.models import Notification, User
from app.notifications import KNOWLEDGE_UPDATE, add_notification
from tests.test_api.conftest import auth, client_for


@pytest.fixture()
async def app(make_app):
    return await make_app(notifications_router)


async def _user(sm, sub: str) -> uuid.UUID:
    """The user a token with ``sub`` maps to (created like the API does)."""
    async with sm() as s:
        existing = (
            await s.execute(select(User).where(User.external_id == sub))
        ).scalar_one_or_none()
        if existing:
            return existing.id
        now = datetime.now(timezone.utc)
        user = User(id=uuid.uuid4(), external_id=sub, created_at=now, updated_at=now)
        s.add(user)
        await s.commit()
        return user.id


async def _notify(sm, user_id, title: str, *, minutes_ago: int = 0) -> uuid.UUID:
    async with sm() as s:
        n = add_notification(
            s,
            user_id=user_id,
            type=KNOWLEDGE_UPDATE,
            title=title,
            body="Rust: 2 new sources",
        )
        n.created_at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        await s.commit()
        return n.id


@pytest.mark.asyncio
async def test_lists_newest_first_in_the_frontend_shape(app, make_app):
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    await _notify(sm, alice, "older", minutes_ago=10)
    newest = await _notify(sm, alice, "newer")
    bob = await _user(sm, "bob")
    await _notify(sm, bob, "not yours")

    async with client_for(app) as c:
        res = await c.get("/api/v1/notifications", headers=auth("alice"))
    assert res.status_code == 200
    body = res.json()
    assert [n["title"] for n in body] == ["newer", "older"]
    first = body[0]
    assert first["id"] == str(newest)
    assert set(first) == {
        "id",
        "type",
        "title",
        "body",
        "session_id",
        "suggestion_id",
        "suggestion_query",
        "is_read",
        "created_at",
    }
    assert first["type"] == "knowledge_update" and first["is_read"] is False


@pytest.mark.asyncio
async def test_mark_read_unread_filter_and_read_all(app, make_app):
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    one = await _notify(sm, alice, "one")
    await _notify(sm, alice, "two")
    await _notify(sm, alice, "three")

    async with client_for(app) as c:
        res = await c.patch(f"/api/v1/notifications/{one}/read", headers=auth("alice"))
        assert res.status_code == 204
        # Marking again is harmless.
        assert (
            await c.patch(f"/api/v1/notifications/{one}/read", headers=auth("alice"))
        ).status_code == 204
        unread = (
            await c.get("/api/v1/notifications?unread=true", headers=auth("alice"))
        ).json()
        assert {n["title"] for n in unread} == {"two", "three"}

        assert (
            await c.post("/api/v1/notifications/read-all", headers=auth("alice"))
        ).status_code == 204
        assert (
            await c.get("/api/v1/notifications?unread=true", headers=auth("alice"))
        ).json() == []

    async with sm() as s:
        stored = await s.get(Notification, one)
        assert stored is not None and stored.is_read is True


@pytest.mark.asyncio
async def test_other_users_notifications_are_not_found(app, make_app):
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    nid = await _notify(sm, alice, "private")
    async with client_for(app) as c:
        res = await c.patch(f"/api/v1/notifications/{nid}/read", headers=auth("bob"))
        assert res.status_code == 404
        res = await c.patch(
            f"/api/v1/notifications/{uuid.uuid4()}/read", headers=auth("alice")
        )
        assert res.status_code == 404
        assert (await c.get("/api/v1/notifications")).status_code == 401


@pytest.mark.asyncio
async def test_limit(app, make_app):
    sm = make_app.sessionmaker
    alice = await _user(sm, "alice")
    for i in range(5):
        await _notify(sm, alice, f"n{i}", minutes_ago=i)
    async with client_for(app) as c:
        res = await c.get("/api/v1/notifications?limit=2", headers=auth("alice"))
    assert [n["title"] for n in res.json()] == ["n0", "n1"]
