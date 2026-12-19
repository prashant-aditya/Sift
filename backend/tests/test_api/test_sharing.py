"""Collaborative sessions (CP-3.9.4): share creation, viewer access, editor
access, and unauthorized access blocked."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.api.routes.export import router as export_router
from app.api.routes.research import router as research_router
from app.api.routes.sessions import router as sessions_router
from app.api.routes.sharing import router as sharing_router
from app.db.models import ResearchSession, ResearchTurn, User
from tests.test_api.conftest import auth, client_for

OWNER = auth("owner", email="owner@example.test")
VIEWER = auth("viewer", email="viewer@example.test")
EDITOR = auth("editor", email="editor@example.test")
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
        research_router, sessions_router, sharing_router, export_router, pipeline=True
    )


async def _owned_session(c) -> str:
    res = await c.post(
        "/api/v1/research",
        json={"query": "How does Raft elect a leader?"},
        headers=OWNER,
    )
    assert res.status_code == 200
    complete = next(e for e in _events(res.text) if e["event"] == "complete")
    return complete["data"]["session_id"]


async def _link(c, session_id: str, role: str) -> dict:
    res = await c.post(
        f"/api/v1/sessions/{session_id}/share", json={"role": role}, headers=OWNER
    )
    assert res.status_code == 200, res.text
    return res.json()


class TestShareCreation:
    @pytest.mark.asyncio
    async def test_owner_gets_a_stable_link_per_role(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            viewer_link = await _link(c, sid, "viewer")
            assert viewer_link["role"] == "viewer"
            assert len(viewer_link["token"]) >= 32
            assert viewer_link["url"] == (
                f"http://localhost:3000/session/{sid}?share={viewer_link['token']}"
            )
            assert viewer_link["collaborators"] == []

            again = await _link(c, sid, "viewer")
            assert again["token"] == viewer_link["token"]
            editor_link = await _link(c, sid, "editor")
            assert editor_link["token"] != viewer_link["token"]

    @pytest.mark.asyncio
    async def test_only_the_owner_can_share(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "editor"))["token"]
            await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=EDITOR)

            for headers, expected in ((EDITOR, 403), (STRANGER, 404)):
                res = await c.post(
                    f"/api/v1/sessions/{sid}/share",
                    json={"role": "viewer"},
                    headers=headers,
                )
                assert res.status_code == expected
            assert (
                await c.post(f"/api/v1/sessions/{sid}/share", json={"role": "viewer"})
            ).status_code == 401
            assert (
                await c.post(
                    f"/api/v1/sessions/{sid}/share",
                    json={"role": "owner"},
                    headers=OWNER,
                )
            ).status_code == 422


class TestViewerAccess:
    @pytest.mark.asyncio
    async def test_viewer_joins_reads_but_cannot_change(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "viewer"))["token"]

            joined = await c.get(
                f"/api/v1/sessions/{sid}?share={token}", headers=VIEWER
            )
            assert joined.status_code == 200
            assert joined.json()["role"] == "viewer"
            assert len(joined.json()["turns"]) == 1

            # Access sticks without the link afterwards.
            again = await c.get(f"/api/v1/sessions/{sid}", headers=VIEWER)
            assert again.status_code == 200 and again.json()["role"] == "viewer"
            assert (
                await c.get(f"/api/v1/sessions/{sid}/graph", headers=VIEWER)
            ).status_code == 200
            assert (
                await c.get(
                    f"/api/v1/sessions/{sid}/export?format=json", headers=VIEWER
                )
            ).status_code == 200

            followup = await c.post(
                f"/api/v1/research/{sid}/followup",
                json={"query": "And log replication?"},
                headers=VIEWER,
            )
            assert followup.status_code == 403
            rename = await c.patch(
                f"/api/v1/sessions/{sid}", json={"name": "mine now"}, headers=VIEWER
            )
            assert rename.status_code == 403
            assert (
                await c.delete(f"/api/v1/sessions/{sid}", headers=VIEWER)
            ).status_code == 403

            collaborators = (
                await c.get(f"/api/v1/sessions/{sid}/collaborators", headers=OWNER)
            ).json()["collaborators"]
            assert [(x["email"], x["role"]) for x in collaborators] == [
                ("viewer@example.test", "viewer")
            ]

    @pytest.mark.asyncio
    async def test_signed_out_link_holder_can_read_only(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "editor"))["token"]
            res = await c.get(f"/api/v1/sessions/{sid}?share={token}")
            assert res.status_code == 200
            assert res.json()["role"] == "viewer"

    @pytest.mark.asyncio
    async def test_shared_sessions_listed_on_request(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "viewer"))["token"]
            await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=VIEWER)

            own_only = (await c.get("/api/v1/sessions", headers=VIEWER)).json()["data"]
            assert own_only == []
            shared = (
                await c.get("/api/v1/sessions?include_shared=true", headers=VIEWER)
            ).json()["data"]
            assert [(s["id"], s["role"]) for s in shared] == [(sid, "viewer")]
            owner_view = (await c.get("/api/v1/sessions", headers=OWNER)).json()["data"]
            assert [(s["id"], s["role"]) for s in owner_view] == [(sid, "owner")]


class TestEditorAccess:
    @pytest.mark.asyncio
    async def test_editor_adds_followups_to_the_owners_session(self, app, make_app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "editor"))["token"]
            joined = await c.get(
                f"/api/v1/sessions/{sid}?share={token}", headers=EDITOR
            )
            assert joined.json()["role"] == "editor"

            res = await c.post(
                f"/api/v1/research/{sid}/followup",
                json={"query": "And log replication?"},
                headers=EDITOR,
            )
            assert res.status_code == 200
            assert any(e["event"] == "complete" for e in _events(res.text))

            # Editors still can't rename or share.
            assert (
                await c.patch(
                    f"/api/v1/sessions/{sid}", json={"name": "x"}, headers=EDITOR
                )
            ).status_code == 403

        async with make_app.sessionmaker() as s:
            session = await s.get(ResearchSession, __import__("uuid").UUID(sid))
            owner = (
                await s.execute(select(User).where(User.external_id == "owner"))
            ).scalar_one()
            assert session.user_id == owner.id
            turns = (
                (
                    await s.execute(
                        select(ResearchTurn).where(
                            ResearchTurn.session_id == session.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(turns) == 2

    @pytest.mark.asyncio
    async def test_a_viewer_link_never_downgrades_an_editor(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            editor_token = (await _link(c, sid, "editor"))["token"]
            viewer_token = (await _link(c, sid, "viewer"))["token"]
            await c.get(f"/api/v1/sessions/{sid}?share={viewer_token}", headers=EDITOR)
            up = await c.get(
                f"/api/v1/sessions/{sid}?share={editor_token}", headers=EDITOR
            )
            assert up.json()["role"] == "editor"
            down = await c.get(
                f"/api/v1/sessions/{sid}?share={viewer_token}", headers=EDITOR
            )
            assert down.json()["role"] == "editor"
            owner = await c.get(
                f"/api/v1/sessions/{sid}?share={viewer_token}", headers=OWNER
            )
            assert owner.json()["role"] == "owner"


class TestUnauthorizedAccessBlocked:
    @pytest.mark.asyncio
    async def test_strangers_and_bad_links_see_nothing(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            await _link(c, sid, "viewer")

            assert (
                await c.get(f"/api/v1/sessions/{sid}", headers=STRANGER)
            ).status_code == 404
            assert (
                await c.get(
                    f"/api/v1/sessions/{sid}?share=wrong-token", headers=STRANGER
                )
            ).status_code == 404
            assert (await c.get(f"/api/v1/sessions/{sid}")).status_code == 401
            assert (
                await c.get(f"/api/v1/sessions/{sid}?share=wrong-token")
            ).status_code == 404
            assert (
                await c.get(f"/api/v1/sessions/{sid}/collaborators", headers=STRANGER)
            ).status_code == 404
            assert (
                await c.get(f"/api/v1/sessions/{sid}/graph", headers=STRANGER)
            ).status_code == 404
            assert (
                await c.get(f"/api/v1/sessions/{sid}/export", headers=STRANGER)
            ).status_code == 404
            assert (
                await c.post(
                    f"/api/v1/research/{sid}/followup",
                    json={"query": "Let me in?"},
                    headers=STRANGER,
                )
            ).status_code == 404

    @pytest.mark.asyncio
    async def test_a_link_for_another_session_does_not_open_this_one(self, app):
        async with client_for(app) as c:
            first = await _owned_session(c)
            second = await _owned_session(c)
            token = (await _link(c, first, "editor"))["token"]
            res = await c.get(
                f"/api/v1/sessions/{second}?share={token}", headers=STRANGER
            )
            assert res.status_code == 404

    @pytest.mark.asyncio
    async def test_revoked_links_stop_working_and_removal_ends_access(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "viewer"))["token"]
            await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=VIEWER)

            assert (
                await c.delete(f"/api/v1/sessions/{sid}/share", headers=VIEWER)
            ).status_code == 403
            assert (
                await c.delete(f"/api/v1/sessions/{sid}/share", headers=OWNER)
            ).status_code == 204
            assert (
                await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=STRANGER)
            ).status_code == 404
            # Already joined: still has access until removed.
            assert (
                await c.get(f"/api/v1/sessions/{sid}", headers=VIEWER)
            ).status_code == 200

            viewer_id = (
                await c.get(f"/api/v1/sessions/{sid}/collaborators", headers=OWNER)
            ).json()["collaborators"][0]["id"]
            assert (
                await c.delete(
                    f"/api/v1/sessions/{sid}/collaborators/{viewer_id}", headers=OWNER
                )
            ).status_code == 204
            assert (
                await c.get(f"/api/v1/sessions/{sid}", headers=VIEWER)
            ).status_code == 404
            assert (
                await c.delete(
                    f"/api/v1/sessions/{sid}/collaborators/{viewer_id}", headers=OWNER
                )
            ).status_code == 404

    @pytest.mark.asyncio
    async def test_a_collaborator_can_leave_but_not_remove_others(self, app):
        async with client_for(app) as c:
            sid = await _owned_session(c)
            token = (await _link(c, sid, "editor"))["token"]
            await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=VIEWER)
            await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=EDITOR)
            people = {
                x["email"]: x["id"]
                for x in (
                    await c.get(f"/api/v1/sessions/{sid}/collaborators", headers=EDITOR)
                ).json()["collaborators"]
            }
            assert (
                await c.delete(
                    f"/api/v1/sessions/{sid}/collaborators/{people['viewer@example.test']}",
                    headers=EDITOR,
                )
            ).status_code == 403
            assert (
                await c.delete(
                    f"/api/v1/sessions/{sid}/collaborators/{people['editor@example.test']}",
                    headers=EDITOR,
                )
            ).status_code == 204
            assert (
                await c.get(f"/api/v1/sessions/{sid}", headers=EDITOR)
            ).status_code == 404


@pytest.mark.asyncio
async def test_collaborator_email_follows_the_latest_token(app):
    async with client_for(app) as c:
        sid = await _owned_session(c)
        token = (await _link(c, sid, "viewer"))["token"]
        await c.get(f"/api/v1/sessions/{sid}?share={token}", headers=VIEWER)
        await c.get(
            f"/api/v1/sessions/{sid}", headers=auth("viewer", email="new@example.test")
        )
        people = (
            await c.get(f"/api/v1/sessions/{sid}/collaborators", headers=OWNER)
        ).json()["collaborators"]
        assert [p["email"] for p in people] == ["new@example.test"]
