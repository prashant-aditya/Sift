"""When scheduled research runs (CP-3.7.x).

Celery Beat starts ``run_scheduled_research`` every day at 07:00 UTC. A daily
schedule runs at every one of those slots; a weekly one when its last run is
about a week old. A run started by hand ("Run now") counts as the last run,
so the next slot skips a schedule that already ran within the window.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Protocol

RUN_HOUR_UTC = 7

# A little slack, so a run that started a few minutes late yesterday doesn't
# make today's slot look too early.
_MIN_GAP = {
    "daily": timedelta(hours=20),
    "weekly": timedelta(days=7) - timedelta(hours=4),
}

TOPIC_PLACEHOLDER = "{topic}"


class ScheduleLike(Protocol):
    frequency: str
    is_active: bool
    last_run: datetime | None


def _aware(value: datetime) -> datetime:
    # SQLite returns naive datetimes; every stored time is UTC.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def is_due(schedule: ScheduleLike, now: datetime) -> bool:
    """Should the beat slot at ``now`` run this schedule?"""
    if not schedule.is_active:
        return False
    if schedule.last_run is None:
        return True
    gap = _MIN_GAP.get(schedule.frequency, _MIN_GAP["daily"])
    return _aware(now) - _aware(schedule.last_run) >= gap


def next_run(schedule: ScheduleLike, now: datetime) -> datetime | None:
    """The next 07:00 UTC slot that will run this schedule, or None if paused."""
    if not schedule.is_active:
        return None
    now = _aware(now)
    slot = datetime.combine(now.date(), time(RUN_HOUR_UTC), tzinfo=timezone.utc)
    if slot <= now:
        slot += timedelta(days=1)
    for _ in range(9):
        if is_due(schedule, slot):
            return slot
        slot += timedelta(days=1)
    return slot


def build_query(template: str, topic: str) -> str:
    """The research question for one topic of a schedule."""
    template = " ".join(template.split())
    topic = " ".join(topic.split())
    if TOPIC_PLACEHOLDER in template:
        return template.replace(TOPIC_PLACEHOLDER, topic)
    return f"{template} {topic}".strip() if topic else template
