"""Timestamps load as UTC with their offset, so the API never sends a time
the browser would read as local time (SQLite drops the offset)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.models import Base, ResearchSession, User, UTCDateTime

IST = timezone(timedelta(hours=5, minutes=30))


class _Out(BaseModel):
    created_at: datetime


async def test_sqlite_round_trip_keeps_utc(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'utc.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessionmaker() as db:
            user = User(id=uuid4(), external_id="utc-user")
            db.add(user)
            await db.flush()
            # 10:00 in India is 04:30 UTC.
            db.add(
                ResearchSession(
                    id=uuid4(),
                    user_id=user.id,
                    created_at=datetime(2026, 12, 21, 10, 0, tzinfo=IST),
                )
            )
            await db.commit()

        async with sessionmaker() as db:
            row = (await db.execute(select(ResearchSession))).scalar_one()

        assert row.created_at == datetime(2026, 12, 21, 4, 30, tzinfo=timezone.utc)
        assert row.created_at.tzinfo is not None
        assert row.updated_at.tzinfo is not None
        sent = _Out(created_at=row.created_at).model_dump_json()
        assert '"2026-12-21T04:30:00Z"' in sent
    finally:
        await engine.dispose()


def test_naive_values_are_taken_as_utc():
    column = UTCDateTime()
    naive = datetime(2026, 12, 21, 4, 30)
    expected = naive.replace(tzinfo=timezone.utc)

    assert column.process_bind_param(naive, None) == expected  # type: ignore[arg-type]
    assert column.process_result_value(naive, None) == expected  # type: ignore[arg-type]
    assert column.process_bind_param(None, None) is None  # type: ignore[arg-type]
    assert column.process_result_value(None, None) is None  # type: ignore[arg-type]
