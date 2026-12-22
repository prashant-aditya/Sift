"""Waiting for many task results at once (the API does, one per research)."""

from __future__ import annotations

import asyncio
import threading
import time

import pytest
from celery import Celery

from app.core.orchestrator import _wait_for_result
from workers.result_backend import PollingRedisBackend, with_polling


def test_redis_results_are_polled_and_never_subscribed_to():
    app = Celery("t")
    app.backend_cls = with_polling("redis://localhost:6390/0")
    backend = app.backend
    assert isinstance(backend, PollingRedisBackend)
    assert backend.is_async is False
    # The stock backend opens its shared pub/sub connection here; no Redis is
    # listening on this port, so that would fail.
    backend.on_task_call(producer=None, task_id="abc")
    assert backend.result_consumer._pubsub is None
    assert backend.connparams["port"] == 6390


def test_other_backends_are_left_alone():
    assert with_polling("cache+memory://") == "cache+memory://"
    assert with_polling("rediss://host:6379/0").endswith("+rediss://host:6379/0")


def test_the_app_uses_it():
    from workers.celery_app import celery_app

    # Also when CELERY_RESULT_BACKEND is set, as docker-compose.yml does.
    assert isinstance(celery_app.backend, PollingRedisBackend)


class _SlowResult:
    """Ready after *seconds*, like a task still running."""

    def __init__(self, value: object, seconds: float) -> None:
        self._value, self._at = value, time.monotonic() + seconds

    def ready(self) -> bool:
        return time.monotonic() >= self._at

    def get(self, timeout: float) -> object:
        assert self.ready(), "get() would block a thread"
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


async def test_many_waits_run_side_by_side_on_few_threads():
    # 60 waits of 0.4 s; blocking threads (at most 32) would need two rounds.
    before = threading.active_count()
    started = time.monotonic()
    results = await asyncio.gather(
        *(
            _wait_for_result(_SlowResult(i, 0.4), timeout=5, interval=0.05)
            for i in range(60)
        )
    )
    assert results == list(range(60))
    assert time.monotonic() - started < 1.5
    assert threading.active_count() - before <= 32


async def test_a_task_that_never_finishes_times_out():
    with pytest.raises(TimeoutError):
        await _wait_for_result(_SlowResult(None, 60), timeout=0.2, interval=0.05)


async def test_a_failed_task_raises_its_error():
    with pytest.raises(ValueError, match="boom"):
        await _wait_for_result(_SlowResult(ValueError("boom"), 0), timeout=1)
