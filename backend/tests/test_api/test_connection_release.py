"""Database connections go back to the pool, on errors too."""

from __future__ import annotations

import gc
import uuid

import pytest

from app.api.routes.notifications import router as notifications_router
from app.api.routes.schedules import router as schedules_router
from app.api.routes.sharing import router as sharing_router
from app.api.routes.suggestions import router as suggestions_router
from tests.test_api.conftest import auth, client_for

MISSING = uuid.uuid4()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("PATCH", f"/api/v1/notifications/{MISSING}/read"),
        ("DELETE", f"/api/v1/schedules/{MISSING}"),
        ("GET", f"/api/v1/sessions/{MISSING}/collaborators"),
        ("POST", f"/api/v1/suggestions/{MISSING}/dismiss"),
    ],
)
async def test_a_404_gives_its_connection_back(make_app, method, path):
    app = await make_app(
        notifications_router, schedules_router, sharing_router, suggestions_router
    )
    # Without the garbage collector, only code that closes the session itself
    # can return the connection.
    gc.disable()
    try:
        async with client_for(app) as client:
            response = await client.request(method, path, headers=auth())
        assert response.status_code == 404
        assert make_app.engine.pool.checkedout() == 0
    finally:
        gc.enable()
