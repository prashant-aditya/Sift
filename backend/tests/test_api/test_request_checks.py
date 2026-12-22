"""Requests that must be refused before any research starts."""

from __future__ import annotations

import jwt
import pytest

from app.api.routes.research import router as research_router
from app.api.routes.sessions import router as sessions_router
from tests.test_api.conftest import JWT_SECRET, auth, client_for


@pytest.fixture()
async def app(make_app):
    return await make_app(research_router, sessions_router, pipeline=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"query": "      "},
        {"query": "  a  "},
        {"query": "A valid question", "sources": ["x" * 101]},
        {"query": "A valid question", "sources": ["web"] * 51},
    ],
)
async def test_blank_questions_and_oversized_source_lists(app, body):
    async with client_for(app) as client:
        assert (await client.post("/api/v1/research", json=body)).status_code == 422


@pytest.mark.asyncio
async def test_a_token_that_never_expires(app):
    token = jwt.encode({"sub": "owner"}, JWT_SECRET, algorithm="HS256")
    async with client_for(app) as client:
        response = await client.get(
            "/api/v1/sessions", headers={"Authorization": f"Bearer {token}"}
        )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_a_deleted_session_takes_no_followups(app):
    async with client_for(app) as client:
        await client.post(
            "/api/v1/research", json={"query": "How does Raft work?"}, headers=auth()
        )
        listed = (await client.get("/api/v1/sessions", headers=auth())).json()
        path = listed["data"][0]["id"]
        await client.delete(f"/api/v1/sessions/{path}", headers=auth())
        response = await client.post(
            f"/api/v1/research/{path}/followup",
            json={"query": "Still there?"},
            headers=auth(),
        )
    assert response.status_code == 409
