"""Reading task results from Redis safely while many requests wait at once."""

from __future__ import annotations

from typing import Any

from celery.backends.base import SyncBackendMixin
from celery.backends.redis import RedisBackend


class PollingRedisBackend(SyncBackendMixin, RedisBackend):
    """Celery's Redis backend, reading results with plain GETs.

    The stock backend subscribes to every result on one shared pub/sub
    connection. The API waits for several research runs at once, each from its
    own thread, and two threads reading that connection mix up its replies
    ("Protocol Error"). It never recovers: every later run fails until the
    API restarts. GETs go through redis-py's connection pool, which is safe.
    """

    def on_task_call(self, producer: Any, task_id: str) -> None:
        """Don't subscribe: nothing would read the messages."""


def with_polling(url: str) -> str:
    """The result backend URL to give Celery; other backends stay as they are."""
    if url.startswith(("redis://", "rediss://")):
        return f"{__name__}.{PollingRedisBackend.__name__}+{url}"
    return url
