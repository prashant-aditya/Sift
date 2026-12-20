"""When schedules run (app/scheduling.py)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from app.scheduling import build_query, is_due, next_run

UTC = timezone.utc


@dataclass
class _Schedule:
    frequency: str = "daily"
    is_active: bool = True
    last_run: datetime | None = None


SLOT = datetime(2026, 12, 21, 7, 0, tzinfo=UTC)  # a Monday, 07:00 UTC


class TestIsDue:
    def test_never_run_is_due(self):
        assert is_due(_Schedule(), SLOT)
        assert is_due(_Schedule(frequency="weekly"), SLOT)

    def test_paused_is_never_due(self):
        assert not is_due(_Schedule(is_active=False), SLOT)

    def test_daily_runs_every_slot_but_not_twice_a_day(self):
        assert is_due(_Schedule(last_run=SLOT - timedelta(days=1)), SLOT)
        # A slightly late run yesterday still counts as yesterday's.
        assert is_due(_Schedule(last_run=SLOT - timedelta(hours=23, minutes=50)), SLOT)
        # "Run now" earlier today: today's slot skips it.
        assert not is_due(_Schedule(last_run=SLOT - timedelta(hours=2)), SLOT)

    def test_weekly_waits_about_a_week(self):
        weekly = _Schedule(frequency="weekly", last_run=SLOT - timedelta(days=6))
        assert not is_due(weekly, SLOT)
        weekly.last_run = SLOT - timedelta(days=7, minutes=-10)
        assert is_due(weekly, SLOT)

    def test_naive_times_are_treated_as_utc(self):
        naive_last = (SLOT - timedelta(days=1)).replace(tzinfo=None)
        assert is_due(_Schedule(last_run=naive_last), SLOT)


class TestNextRun:
    def test_next_slot_is_today_before_seven_and_tomorrow_after(self):
        early = datetime(2026, 12, 21, 6, 59, tzinfo=UTC)
        late = datetime(2026, 12, 21, 7, 1, tzinfo=UTC)
        assert next_run(_Schedule(), early) == SLOT
        assert next_run(_Schedule(), late) == SLOT + timedelta(days=1)

    def test_weekly_next_run_is_a_week_after_the_last(self):
        weekly = _Schedule(frequency="weekly", last_run=SLOT)
        assert next_run(weekly, SLOT + timedelta(hours=1)) == SLOT + timedelta(days=7)

    def test_paused_has_no_next_run(self):
        assert next_run(_Schedule(is_active=False), SLOT) is None


@pytest.mark.parametrize(
    ("template", "topic", "expected"),
    [
        ("What changed in {topic}?", "Rust", "What changed in Rust?"),
        ("Latest news on", "Rust", "Latest news on Rust"),
        ("  Latest   on {topic} ", "  Rust  async ", "Latest on Rust async"),
        ("Daily AI digest", "", "Daily AI digest"),
    ],
)
def test_build_query(template, topic, expected):
    assert build_query(template, topic) == expected
