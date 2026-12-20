"""Live agent events from Celery workers to the API (Redis pub/sub).

Each multi-agent run gets a channel, ``sift:agent-run:<run_id>``. The API
subscribes before it queues the specialists; each worker publishes:

- ``{"kind": "started", "agent": ...}`` as soon as it picks the task up,
- ``{"kind": "event", "agent": ..., "event": {"type": ..., "data": ...}}``
  for every step it reports,
- ``{"kind": "done", "agent": ..., "outcome": {...}}`` (or ``"error"``) at
  the end, with its findings and evidence.

Pub/sub keeps nothing: a message sent while nobody listens is lost, which is
why the API subscribes first and times out agents that never report.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from redis.asyncio import Redis

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "sift:agent-run:"


def channel(run_id: str) -> str:
    return f"{CHANNEL_PREFIX}{run_id}"


class Subscription:
    """One run's channel, read by the API."""

    def __init__(self, redis: Redis, pubsub: Any, run_id: str) -> None:
        self._redis = redis
        self._pubsub = pubsub
        self.run_id = run_id

    async def get(self, timeout: float) -> Optional[dict[str, Any]]:
        """The next message, or ``None`` after *timeout* seconds."""
        message = await self._pubsub.get_message(
            ignore_subscribe_messages=True, timeout=timeout
        )
        if not message or message.get("type") != "message":
            return None
        try:
            data = json.loads(message["data"])
        except (TypeError, ValueError):
            logger.warning("agent relay: unreadable message on %s", self.run_id)
            return None
        return data if isinstance(data, dict) else None

    async def close(self) -> None:
        try:
            await self._pubsub.unsubscribe(channel(self.run_id))
            await self._pubsub.aclose()
        finally:
            await self._redis.aclose()


class RedisRelay:
    """Publishes and subscribes to agent-run channels."""

    def __init__(self, url: str) -> None:
        self._url = url

    def _client(self) -> Redis:
        return Redis.from_url(self._url, decode_responses=True)

    async def open(self, run_id: str) -> Subscription:
        """Subscribe to *run_id*'s channel (raises if Redis is unreachable)."""
        redis = self._client()
        pubsub = redis.pubsub()
        try:
            await pubsub.subscribe(channel(run_id))
        except Exception:
            await redis.aclose()
            raise
        return Subscription(redis, pubsub, run_id)

    async def publish(self, run_id: str, message: dict[str, Any]) -> None:
        redis = self._client()
        try:
            await redis.publish(channel(run_id), json.dumps(message))
        finally:
            await redis.aclose()


class Publisher:
    """A worker's connection for one run (one Redis client for all its
    messages)."""

    def __init__(self, url: str, run_id: str) -> None:
        self._redis = Redis.from_url(url, decode_responses=True)
        self.run_id = run_id

    async def send(self, message: dict[str, Any]) -> None:
        try:
            await self._redis.publish(channel(self.run_id), json.dumps(message))
        except Exception:
            # The run goes on; the API times the agent out if it hears nothing.
            logger.exception("agent relay: publishing to %s failed", self.run_id)

    async def close(self) -> None:
        await self._redis.aclose()
