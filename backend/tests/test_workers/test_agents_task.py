"""Specialists as Celery tasks (CP-4.4.4): the worker reports start, each
step and the outcome on the run's channel, and reports failures instead of
going quiet. Also the Redis relay the API listens on."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from app.agents import events as relay_module
from app.agents.events import Publisher, RedisRelay, channel
from app.agents.specialists import SpecialistOutcome
from tests.test_agents.fakes import FakeAdapter, make_deps
from workers import agents as worker
from workers.celery_app import celery_app

TEXT = (
    "Raft elects a leader with randomized election timeouts of 150 to 300 ms, "
    "which keeps split votes rare in practice."
)


class RecordingPublisher:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def send(self, message: dict[str, Any]) -> None:
        self.messages.append(message)


def _request() -> dict[str, Any]:
    return {"session_id": str(uuid4()), "query": "How does Raft elect a leader?"}


class TestRunSpecialist:
    async def test_reports_start_steps_and_the_outcome(self):
        pub = RecordingPublisher()
        deps = make_deps(
            [FakeAdapter("arxiv", text=TEXT), FakeAdapter("wikipedia", text=TEXT)]
        )
        summary = await worker.run_specialist_async(
            "run-1", "academic", _request(), publisher=pub, make_deps=lambda _u: deps
        )
        kinds = [m["kind"] for m in pub.messages]
        assert kinds[0] == "started" and kinds[-1] == "done"
        assert "event" in kinds
        assert all(m["agent"] == "academic" for m in pub.messages)
        done = pub.messages[-1]
        outcome = SpecialistOutcome.model_validate(done["outcome"])
        assert outcome.agent == "academic" and outcome.chunks
        # The message survives the trip through Redis as JSON.
        json.dumps(done)
        assert summary["agent"] == "academic" and summary["passages"] == len(
            outcome.chunks
        )

    async def test_failures_are_reported_not_swallowed(self):
        pub = RecordingPublisher()

        def broken(_user):
            raise RuntimeError("no database")

        summary = await worker.run_specialist_async(
            "run-2", "practitioner", _request(), publisher=pub, make_deps=broken
        )
        assert pub.messages[-1] == {
            "kind": "done",
            "agent": "practitioner",
            "error": "failed (RuntimeError)",
        }
        assert summary["error"] == "failed (RuntimeError)"

    async def test_bad_requests_fail_cleanly(self):
        pub = RecordingPublisher()
        await worker.run_specialist_async(
            "run-3",
            "academic",
            {"query": "missing session"},
            publisher=pub,
            make_deps=lambda _u: None,
        )
        assert pub.messages[-1]["error"] == "failed (ValidationError)"

    def test_task_is_registered_on_the_agents_queue(self, monkeypatch):
        assert "workers.agents.run_specialist" in celery_app.tasks
        routes = celery_app.conf.task_routes
        assert routes["workers.agents.*"] == {"queue": "agents"}
        task = celery_app.tasks["workers.agents.run_specialist"]
        assert task.time_limit > task.soft_time_limit > worker._TIMEOUT_S

        seen: dict[str, Any] = {}

        async def fake_run(run_id, agent_type, request):
            seen.update(run_id=run_id, agent=agent_type, request=request)
            return {"agent": agent_type}

        monkeypatch.setattr(worker, "run_specialist_async", fake_run)
        out = worker.run_specialist(run_id="r", agent_type="academic", request={"q": 1})
        assert out == {"agent": "academic"}
        assert seen == {"run_id": "r", "agent": "academic", "request": {"q": 1}}


class FakePubSub:
    def __init__(self, broker: "FakeRedis") -> None:
        self.broker = broker
        self.channels: list[str] = []
        self.closed = False

    async def subscribe(self, name: str) -> None:
        if self.broker.down:
            raise ConnectionError("redis down")
        self.channels.append(name)

    async def unsubscribe(self, name: str) -> None:
        self.channels.remove(name)

    async def get_message(self, ignore_subscribe_messages: bool, timeout: float):
        return self.broker.queue.pop(0) if self.broker.queue else None

    async def aclose(self) -> None:
        self.closed = True


class FakeRedis:
    def __init__(self, down: bool = False) -> None:
        self.down = down
        self.queue: list[dict[str, Any]] = []
        self.published: list[tuple[str, str]] = []
        self.closed = 0

    def pubsub(self) -> FakePubSub:
        return FakePubSub(self)

    async def publish(self, name: str, data: str) -> None:
        if self.down:
            raise ConnectionError("redis down")
        self.published.append((name, data))

    async def aclose(self) -> None:
        self.closed += 1


@pytest.fixture()
def fake_redis(monkeypatch):
    broker = FakeRedis()
    monkeypatch.setattr(
        relay_module.Redis, "from_url", staticmethod(lambda *a, **k: broker)
    )
    return broker


class TestRelay:
    async def test_messages_go_out_on_the_runs_channel(self, fake_redis):
        await RedisRelay("redis://x").publish("abc", {"kind": "started"})
        assert fake_redis.published == [(channel("abc"), '{"kind": "started"}')]
        assert channel("abc") == "sift:agent-run:abc"

        pub = Publisher("redis://x", "abc")
        await pub.send({"kind": "done"})
        await pub.close()
        assert fake_redis.published[-1] == (channel("abc"), '{"kind": "done"}')

    async def test_publish_failures_do_not_stop_the_worker(self, fake_redis):
        fake_redis.down = True
        pub = Publisher("redis://x", "abc")
        await pub.send({"kind": "event"})  # logged, not raised

    async def test_subscription_reads_messages_and_skips_junk(self, fake_redis):
        sub = await RedisRelay("redis://x").open("run")
        fake_redis.queue = [
            {"type": "message", "data": '{"kind": "started", "agent": "academic"}'},
            {"type": "message", "data": "not json"},
            {"type": "message", "data": "[1, 2]"},
            {"type": "subscribe", "data": 1},
        ]
        assert await sub.get(0.1) == {"kind": "started", "agent": "academic"}
        assert await sub.get(0.1) is None
        assert await sub.get(0.1) is None
        assert await sub.get(0.1) is None
        assert await sub.get(0.1) is None  # nothing left
        await sub.close()
        assert fake_redis.closed == 1

    async def test_open_fails_loudly_when_redis_is_down(self, fake_redis):
        fake_redis.down = True
        with pytest.raises(ConnectionError):
            await RedisRelay("redis://x").open("run")
        assert fake_redis.closed == 1
