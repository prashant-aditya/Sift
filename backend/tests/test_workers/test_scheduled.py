"""Scheduled research (CP-3.7.2, CP-3.7.3, CP-3.7.5): the Celery Beat entry,
picking due schedules, and storing each run's results."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from celery.schedules import crontab
from sqlalchemy import select

from app.db.models import (
    Base,
    Notification,
    ResearchSchedule,
    ResearchSession,
    User,
)
from app.db.session import create_engine, create_sessionmaker
from workers import scheduled
from workers.celery_app import celery_app
from workers.scheduled import due_schedule_ids, run_schedule_once

UTC = timezone.utc
SLOT = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)


class FakeOrchestrator:
    """Stands in for ResearchOrchestrator: saves a session per question and
    streams a ``complete`` event citing ``urls[query]``."""

    def __init__(
        self,
        sessionmaker: Any,
        urls: dict[str, list[str]],
        *,
        fail: frozenset[str] = frozenset(),
        crash: frozenset[str] = frozenset(),
    ) -> None:
        self._sm = sessionmaker
        self._urls = urls
        self._fail = fail
        self._crash = crash
        self.calls: list[tuple[str, Any, str, UUID]] = []
        self.drained = False

    async def research(self, query, sources, depth, *, user_id):
        self.calls.append((query, sources, depth, user_id))
        if query in self._crash:
            raise RuntimeError("source fan-out crashed")
        if query in self._fail:
            yield {"event": "error", "data": json.dumps({"message": "LLM timed out"})}
            return
        session_id = uuid.uuid4()
        now = datetime.now(UTC)
        async with self._sm() as db:
            db.add(
                ResearchSession(
                    id=session_id,
                    user_id=user_id,
                    name=query,
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.commit()
        yield {"event": "status", "data": json.dumps({"phase": "searching"})}
        yield {
            "event": "complete",
            "data": json.dumps(
                {
                    "session_id": str(session_id),
                    "citations": [{"url": u} for u in self._urls.get(query, [])]
                    + [{"url": ""}],
                }
            ),
        }

    async def drain_background_tasks(self) -> None:
        self.drained = True


@pytest.fixture()
async def db(tmp_path):
    class _S:
        database_url = f"sqlite+aiosqlite:///{tmp_path / 'scheduled.db'}"

    engine = create_engine(_S())  # type: ignore[arg-type]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield create_sessionmaker(engine)
    await engine.dispose()


async def _add_user(sm) -> UUID:
    user_id = uuid.uuid4()
    now = datetime.now(UTC)
    async with sm() as s:
        s.add(
            User(id=user_id, external_id=f"u-{user_id}", created_at=now, updated_at=now)
        )
        await s.commit()
    return user_id


async def _add_schedule(sm, user_id: UUID, **fields: Any) -> UUID:
    now = datetime.now(UTC)
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "user_id": user_id,
        "query_template": "What's new in {topic}?",
        "topics": ["Rust", "Go"],
        "frequency": "daily",
        "sources": ["wikipedia"],
        "depth": "quick",
        "is_active": True,
        "last_run": None,
        "last_results": {},
        "created_at": now,
        "updated_at": now,
    }
    values.update(fields)
    async with sm() as s:
        s.add(ResearchSchedule(**values))
        await s.commit()
    return values["id"]


async def _notifications(sm, user_id: UUID) -> list[Notification]:
    async with sm() as s:
        return list(
            (
                await s.execute(
                    select(Notification)
                    .where(Notification.user_id == user_id)
                    .order_by(Notification.created_at)
                )
            ).scalars()
        )


class TestBeatRegistration:
    def test_daily_beat_at_seven_utc(self):
        entry = celery_app.conf.beat_schedule["scheduled-research-daily"]
        assert entry["task"] == "workers.scheduled.run_scheduled_research"
        assert entry["schedule"] == crontab(hour=7, minute=0)
        assert celery_app.conf.timezone == "UTC"

    def test_tasks_are_registered_on_the_background_queue(self):
        assert "workers.scheduled.run_scheduled_research" in celery_app.tasks
        assert "workers.scheduled.run_schedule" in celery_app.tasks
        assert celery_app.conf.task_routes["workers.scheduled.*"] == {
            "queue": "background"
        }
        task = celery_app.tasks["workers.scheduled.run_schedule"]
        assert task.soft_time_limit > 15  # not the 15 s global default


class TestDueSchedules:
    @pytest.mark.asyncio
    async def test_picks_only_due_active_schedules(self, db):
        user = await _add_user(db)
        never = await _add_schedule(db, user)
        yesterday = await _add_schedule(db, user, last_run=SLOT - timedelta(days=1))
        await _add_schedule(db, user, last_run=SLOT - timedelta(hours=1))
        await _add_schedule(db, user, is_active=False)
        await _add_schedule(
            db, user, frequency="weekly", last_run=SLOT - timedelta(days=3)
        )
        week_old = await _add_schedule(
            db, user, frequency="weekly", last_run=SLOT - timedelta(days=7)
        )
        assert set(await due_schedule_ids(db, SLOT)) == {
            str(never),
            str(yesterday),
            str(week_old),
        }


class TestRunSchedule:
    @pytest.mark.asyncio
    async def test_first_run_stores_tagged_sessions_and_notifies(self, db):
        user = await _add_user(db)
        sid = await _add_schedule(db, user)
        orch = FakeOrchestrator(
            db,
            {
                "What's new in Rust?": ["https://a", "https://b", "https://a"],
                "What's new in Go?": ["https://g"],
            },
        )
        result = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )

        assert result["status"] == "ok"
        assert (result["completed"], result["failed"]) == (2, 0)
        assert [c[0] for c in orch.calls] == [
            "What's new in Rust?",
            "What's new in Go?",
        ]
        assert all(
            c[1] == ["wikipedia"] and c[2] == "quick" and c[3] == user
            for c in orch.calls
        )
        assert orch.drained

        async with db() as s:
            schedule = await s.get(ResearchSchedule, sid)
            assert schedule.last_run.replace(tzinfo=UTC) == SLOT
            assert schedule.last_results == {
                "Rust": ["https://a", "https://b"],
                "Go": ["https://g"],
            }
            sessions = list(
                (
                    await s.execute(
                        select(ResearchSession).order_by(ResearchSession.name)
                    )
                ).scalars()
            )
        assert len(sessions) == 2
        assert all(x.tags == ["scheduled"] and x.schedule_id == sid for x in sessions)

        (note,) = await _notifications(db, user)
        assert note.type == "knowledge_update"
        assert note.title == "Your daily briefing is ready: What's new in …?"
        assert note.body == "Rust: 2 sources (first run) · Go: 1 sources (first run)"
        assert str(note.session_id) == result["session_ids"][0]
        assert note.is_read is False

    @pytest.mark.asyncio
    async def test_next_run_reports_new_sources_since_the_last_one(self, db):
        user = await _add_user(db)
        sid = await _add_schedule(
            db,
            user,
            frequency="weekly",
            last_run=SLOT - timedelta(days=7),
            last_results={"Rust": ["https://a", "https://b"], "Go": ["https://g"]},
        )
        orch = FakeOrchestrator(
            db,
            {
                "What's new in Rust?": ["https://a", "https://c", "https://d"],
                "What's new in Go?": ["https://g"],
            },
        )
        result = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )
        assert result["new_sources"] == 2
        (note,) = await _notifications(db, user)
        assert note.title.startswith("Your weekly briefing is ready")
        assert note.body == "Rust: 2 new sources · Go: 0 new sources"

    @pytest.mark.asyncio
    async def test_failed_topics_are_reported_and_keep_their_last_results(self, db):
        user = await _add_user(db)
        sid = await _add_schedule(
            db,
            user,
            topics=["Rust", "Go", "Zig"],
            last_results={"Go": ["https://old-go"]},
        )
        orch = FakeOrchestrator(
            db,
            {"What's new in Rust?": ["https://r"]},
            fail=frozenset({"What's new in Go?"}),
            crash=frozenset({"What's new in Zig?"}),
        )
        result = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )
        assert (result["completed"], result["failed"]) == (1, 2)
        async with db() as s:
            schedule = await s.get(ResearchSchedule, sid)
            assert schedule.last_results == {
                "Go": ["https://old-go"],
                "Rust": ["https://r"],
            }
        (note,) = await _notifications(db, user)
        assert note.title.startswith("Your daily briefing finished with errors")
        assert "Go: failed (LLM timed out)" in note.body
        assert "Zig: failed (source fan-out crashed)" in note.body

    @pytest.mark.asyncio
    async def test_all_topics_failing_still_notifies(self, db):
        user = await _add_user(db)
        sid = await _add_schedule(db, user, topics=["Go"])
        orch = FakeOrchestrator(db, {}, fail=frozenset({"What's new in Go?"}))
        await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )
        (note,) = await _notifications(db, user)
        assert note.title.startswith("Your daily briefing failed")
        assert note.session_id is None

    @pytest.mark.asyncio
    async def test_not_due_is_skipped_unless_forced(self, db):
        user = await _add_user(db)
        sid = await _add_schedule(db, user, last_run=SLOT - timedelta(hours=1))
        orch = FakeOrchestrator(db, {})
        skipped = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )
        assert skipped == {"status": "not_due"}
        assert orch.calls == []

        forced = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT, force=True
        )
        assert forced["status"] == "ok"
        assert len(orch.calls) == 2

    @pytest.mark.asyncio
    async def test_missing_or_deleted_schedule(self, db):
        user = await _add_user(db)
        assert await run_schedule_once(
            uuid.uuid4(), sessionmaker=db, make_orchestrator=lambda: None
        ) == {"status": "missing"}

        sid = await _add_schedule(db, user, topics=["Go"])

        class _DeletesDuringRun(FakeOrchestrator):
            async def drain_background_tasks(self) -> None:
                async with db() as s:
                    await s.delete(await s.get(ResearchSchedule, sid))
                    await s.commit()

        orch = _DeletesDuringRun(db, {"What's new in Go?": ["https://g"]})
        result = await run_schedule_once(
            sid, sessionmaker=db, make_orchestrator=lambda: orch, now=SLOT
        )
        assert result == {"status": "deleted"}
        assert await _notifications(db, user) == []


class TestCeleryTasks:
    """The real task functions, against a SQLite file named by DATABASE_URL."""

    @pytest.fixture()
    def db_url(self, tmp_path, monkeypatch):
        url = f"sqlite+aiosqlite:///{tmp_path / 'tasks.db'}"
        monkeypatch.setenv("DATABASE_URL", url)

        async def _create() -> None:
            class _S:
                database_url = url

            engine = create_engine(_S())  # type: ignore[arg-type]
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            await engine.dispose()

        asyncio.run(_create())
        return url

    @staticmethod
    def _seed(url: str, **fields: Any) -> tuple[UUID, UUID]:
        async def _go() -> tuple[UUID, UUID]:
            class _S:
                database_url = url

            engine = create_engine(_S())  # type: ignore[arg-type]
            sm = create_sessionmaker(engine)
            user = await _add_user(sm)
            sid = await _add_schedule(sm, user, **fields)
            await engine.dispose()
            return user, sid

        return asyncio.run(_go())

    def test_beat_task_queues_each_due_schedule(self, db_url, monkeypatch):
        _, due = self._seed(db_url)
        self._seed(db_url, is_active=False)
        queued: list[dict] = []
        monkeypatch.setattr(
            scheduled.run_schedule,
            "apply_async",
            lambda kwargs=None, **_kw: queued.append(kwargs or {}),
        )
        result = scheduled.run_scheduled_research.run()
        assert result["queued"] == 1
        assert queued == [{"schedule_id": str(due)}]

    def test_run_schedule_task_stores_results(self, db_url, monkeypatch):
        user, sid = self._seed(db_url, topics=["Go"])
        import app.core.factory as factory

        def _build(*, db_sessionmaker):
            return FakeOrchestrator(
                db_sessionmaker, {"What's new in Go?": ["https://g"]}
            )

        monkeypatch.setattr(factory, "build_orchestrator", _build)
        result = scheduled.run_schedule.run(schedule_id=str(sid), force=True)
        assert result["status"] == "ok" and result["completed"] == 1

        async def _check() -> None:
            class _S:
                database_url = db_url

            engine = create_engine(_S())  # type: ignore[arg-type]
            sm = create_sessionmaker(engine)
            async with sm() as s:
                session = (await s.execute(select(ResearchSession))).scalar_one()
                assert session.tags == ["scheduled"]
                assert session.schedule_id == sid
            assert len(await _notifications(sm, user)) == 1
            await engine.dispose()

        asyncio.run(_check())


class TestProactiveAnalysis:
    """The weekly proactive analysis (CP-4.6.4): Beat entry and tasks."""

    def test_weekly_beat_on_monday_morning(self):
        entry = celery_app.conf.beat_schedule["proactive-analysis-weekly"]
        assert entry["task"] == "workers.scheduled.analyze_knowledge_gaps"
        assert entry["schedule"] == crontab(hour=6, minute=0, day_of_week=1)
        assert "workers.scheduled.analyze_knowledge_gaps" in celery_app.tasks
        task = celery_app.tasks["workers.scheduled.analyze_user_knowledge"]
        assert task.soft_time_limit > 15  # not the 15 s global default

    @pytest.fixture()
    def db_url(self, tmp_path, monkeypatch):
        url = f"sqlite+aiosqlite:///{tmp_path / 'proactive.db'}"
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setenv("PROACTIVE_TRENDING_ENABLED", "false")

        async def _create() -> None:
            class _S:
                database_url = url

            engine = create_engine(_S())  # type: ignore[arg-type]
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            await engine.dispose()

        asyncio.run(_create())
        return url

    @staticmethod
    def _run(url: str, fn: Any) -> Any:
        async def _go() -> Any:
            class _S:
                database_url = url

            engine = create_engine(_S())  # type: ignore[arg-type]
            try:
                return await fn(create_sessionmaker(engine))
            finally:
                await engine.dispose()

        return asyncio.run(_go())

    def test_beat_task_queues_each_active_user(self, db_url, monkeypatch):
        async def _seed(sm) -> tuple[UUID, UUID]:
            active, idle = await _add_user(sm), await _add_user(sm)
            now = datetime.now(UTC)
            async with sm() as s:
                s.add_all(
                    [
                        ResearchSession(
                            id=uuid.uuid4(), user_id=active, updated_at=now
                        ),
                        ResearchSession(
                            id=uuid.uuid4(),
                            user_id=idle,
                            updated_at=now - timedelta(days=45),
                        ),
                    ]
                )
                await s.commit()
            return active, idle

        active, _ = self._run(db_url, _seed)
        queued: list[dict] = []
        monkeypatch.setattr(
            scheduled.analyze_user_knowledge,
            "apply_async",
            lambda kwargs=None, **_kw: queued.append(kwargs or {}),
        )
        result = scheduled.analyze_knowledge_gaps.run()
        assert result == {"queued": 1, "user_ids": [str(active)]}
        assert queued == [{"user_id": str(active)}]

    def test_user_task_saves_suggestions_and_notifies(self, db_url):
        from app.db.models import KnowledgeEntity, ResearchSuggestion

        async def _seed(sm) -> UUID:
            user = await _add_user(sm)
            async with sm() as s:
                s.add(
                    KnowledgeEntity(
                        id=uuid.uuid4(),
                        user_id=user,
                        name="raft",
                        type="algorithm",
                        mention_count=3,
                    )
                )
                await s.commit()
            return user

        user = self._run(db_url, _seed)
        result = scheduled.analyze_user_knowledge.run(user_id=str(user))
        assert result["status"] == "ok" and result["new"] == 1

        async def _check(sm) -> None:
            async with sm() as s:
                row = (await s.execute(select(ResearchSuggestion))).scalar_one()
                assert row.title == "Explore raft"
            [note] = await _notifications(sm, user)
            assert note.type == "proactive_research"
            assert note.suggestion_id == row.id

        self._run(db_url, _check)
