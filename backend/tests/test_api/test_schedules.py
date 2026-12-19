"""Scheduled research CRUD (CP-3.7.4, CP-3.7.5: schedule creation)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.api.routes.schedules import router as schedules_router
from tests.test_api.conftest import auth, client_for

BODY = {
    "query_template": "What changed in {topic} this week?",
    "topics": ["Rust", "WebAssembly"],
    "frequency": "daily",
    "sources": ["fake"],
}


@pytest.fixture()
async def app(make_app):
    return await make_app(schedules_router, pipeline=True)


class TestScheduleCrud:
    @pytest.mark.asyncio
    async def test_create_list_update_delete(self, app):
        async with client_for(app) as c:
            created = await c.post("/api/v1/schedules", json=BODY, headers=auth())
            assert created.status_code == 201
            schedule = created.json()
            assert schedule["query_template"] == BODY["query_template"]
            assert schedule["topics"] == ["Rust", "WebAssembly"]
            assert schedule["frequency"] == "daily"
            assert schedule["sources"] == ["fake"]
            assert schedule["depth"] == "standard"
            assert schedule["is_active"] is True
            assert schedule["last_run"] is None
            # Next 07:00 UTC slot.
            next_run = datetime.fromisoformat(schedule["next_run"])
            assert next_run.hour == 7 and next_run > datetime.now(timezone.utc)

            listed = await c.get("/api/v1/schedules", headers=auth())
            assert listed.status_code == 200
            assert [s["id"] for s in listed.json()] == [schedule["id"]]

            paused = await c.patch(
                f"/api/v1/schedules/{schedule['id']}",
                json={"is_active": False, "frequency": "weekly"},
                headers=auth(),
            )
            assert paused.status_code == 200
            assert paused.json()["is_active"] is False
            assert paused.json()["frequency"] == "weekly"
            assert paused.json()["next_run"] is None
            assert paused.json()["topics"] == BODY["topics"]  # untouched

            deleted = await c.delete(
                f"/api/v1/schedules/{schedule['id']}", headers=auth()
            )
            assert deleted.status_code == 204
            assert (await c.get("/api/v1/schedules", headers=auth())).json() == []

    @pytest.mark.asyncio
    async def test_input_is_cleaned(self, app):
        async with client_for(app) as c:
            res = await c.post(
                "/api/v1/schedules",
                json={
                    **BODY,
                    "query_template": "  Latest  on {topic} ",
                    "topics": [" Rust ", "Rust", "", "Go"],
                    "sources": ["FAKE", "fake"],
                },
                headers=auth(),
            )
        assert res.status_code == 201
        body = res.json()
        assert body["query_template"] == "Latest on {topic}"
        assert body["topics"] == ["Rust", "Go"]
        assert body["sources"] == ["fake"]

    @pytest.mark.parametrize(
        "change",
        [
            {"query_template": "   "},
            {"topics": []},
            {"topics": ["  "]},
            {"topics": [f"t{i}" for i in range(11)]},
            {"sources": []},
            {"frequency": "hourly"},
            {"depth": "extreme"},
            {"unexpected": True},
        ],
    )
    @pytest.mark.asyncio
    async def test_invalid_input_is_rejected(self, app, change):
        async with client_for(app) as c:
            res = await c.post(
                "/api/v1/schedules", json={**BODY, **change}, headers=auth()
            )
        assert res.status_code == 422

    @pytest.mark.asyncio
    async def test_unknown_source_is_rejected(self, app):
        async with client_for(app) as c:
            res = await c.post(
                "/api/v1/schedules",
                json={**BODY, "sources": ["fake", "nowhere"]},
                headers=auth(),
            )
        assert res.status_code == 422
        assert "nowhere" in res.json()["detail"]

    @pytest.mark.asyncio
    async def test_needs_sign_in(self, app):
        async with client_for(app) as c:
            assert (await c.get("/api/v1/schedules")).status_code == 401
            assert (await c.post("/api/v1/schedules", json=BODY)).status_code == 401


class TestScheduleIsolation:
    @pytest.mark.asyncio
    async def test_other_users_cannot_see_or_change_a_schedule(self, app):
        async with client_for(app) as c:
            schedule = (
                await c.post("/api/v1/schedules", json=BODY, headers=auth("alice"))
            ).json()
            sid = schedule["id"]
            bob = auth("bob")
            assert (await c.get("/api/v1/schedules", headers=bob)).json() == []
            assert (
                await c.patch(
                    f"/api/v1/schedules/{sid}", json={"is_active": False}, headers=bob
                )
            ).status_code == 404
            assert (
                await c.delete(f"/api/v1/schedules/{sid}", headers=bob)
            ).status_code == 404
            assert (
                await c.post(f"/api/v1/schedules/{sid}/run", headers=bob)
            ).status_code == 404


class TestRunNow:
    @pytest.mark.asyncio
    async def test_queues_a_forced_run_on_the_background_queue(self, app):
        sent: list[tuple[str, dict, str]] = []

        class _Celery:
            def send_task(self, name, kwargs=None, queue=None):
                sent.append((name, kwargs or {}, queue or ""))

        app.state.celery_app = _Celery()
        async with client_for(app) as c:
            sid = (await c.post("/api/v1/schedules", json=BODY, headers=auth())).json()[
                "id"
            ]
            res = await c.post(f"/api/v1/schedules/{sid}/run", headers=auth())
        assert res.status_code == 202
        assert res.json() == {"queued": True, "schedule_id": sid}
        assert sent == [
            (
                "workers.scheduled.run_schedule",
                {"schedule_id": sid, "force": True},
                "background",
            )
        ]

    @pytest.mark.asyncio
    async def test_reports_a_missing_or_broken_worker(self, app):
        async with client_for(app) as c:
            sid = (await c.post("/api/v1/schedules", json=BODY, headers=auth())).json()[
                "id"
            ]
            assert (
                await c.post(f"/api/v1/schedules/{sid}/run", headers=auth())
            ).status_code == 503

            class _Down:
                def send_task(self, *_a, **_kw):
                    raise ConnectionError("broker down")

            app.state.celery_app = _Down()
            assert (
                await c.post(f"/api/v1/schedules/{sid}/run", headers=auth())
            ).status_code == 503
