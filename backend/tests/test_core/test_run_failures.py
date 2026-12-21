"""How a failed research run ends: a clear reason for the reader, and no
empty session left in the history. Also: ``complete`` carries the run time."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from google.genai import errors as genai_errors
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.llm_timeouts import TIMEOUT_MESSAGE, LLMTimeoutError
from app.core.orchestrator import (
    FAILED_MESSAGE,
    MODEL_BUSY_MESSAGE,
    MODEL_FAILED_MESSAGE,
    failure_reason,
)
from app.db.models import Base, ResearchSession, ResearchTurn, User
from app.db.session import create_sessionmaker
from tests.test_core.test_orchestrator_knowledge import _orchestrator, _run


@pytest_asyncio.fixture
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = create_sessionmaker(engine)
    user_id = uuid4()
    async with sm() as session:
        session.add(User(id=user_id, external_id="user"))
        await session.commit()
    yield SimpleNamespace(sm=sm, user_id=user_id)
    await engine.dispose()


def _gemini(code: int) -> genai_errors.APIError:
    cls = genai_errors.ClientError if code < 500 else genai_errors.ServerError
    return cls(code, {"error": {"code": code, "message": "x", "status": "X"}})


def _nvidia(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request(
        "POST", "https://integrate.api.nvidia.com/v1/chat/completions"
    )
    return httpx.HTTPStatusError(
        "error", request=request, response=httpx.Response(status, request=request)
    )


class TestFailureReason:
    @pytest.mark.parametrize(
        ("exc", "code", "message"),
        [
            (_gemini(429), "model_rate_limited", MODEL_BUSY_MESSAGE),
            (_nvidia(429), "model_rate_limited", MODEL_BUSY_MESSAGE),
            (_gemini(503), "model_unavailable", MODEL_FAILED_MESSAGE),
            (_gemini(404), "model_unavailable", MODEL_FAILED_MESSAGE),
            (_nvidia(500), "model_unavailable", MODEL_FAILED_MESSAGE),
            (
                LLMTimeoutError("The answer gave nothing for 60s"),
                "model_timeout",
                TIMEOUT_MESSAGE,
            ),
            (httpx.ReadTimeout("slow"), "timeout", TIMEOUT_MESSAGE),
            (RuntimeError("boom"), "server_error", FAILED_MESSAGE),
        ],
    )
    def test_each_failure_gets_a_code_and_a_plain_message(self, exc, code, message):
        assert failure_reason(exc) == (code, message)

    def test_http_errors_from_other_hosts_are_not_model_errors(self):
        request = httpx.Request("GET", "https://en.wikipedia.org/w/api.php")
        exc = httpx.HTTPStatusError(
            "error", request=request, response=httpx.Response(429, request=request)
        )
        assert failure_reason(exc)[0] == "server_error"


def _failing_synthesis(orch, exc):
    async def synthesize(query, chunks, **kwargs):
        raise exc
        yield  # pragma: no cover - makes this an async generator

    orch._synthesizer.synthesize = synthesize


async def _sessions(db) -> int:
    async with db.sm() as session:
        return (
            await session.execute(select(func.count(ResearchSession.id)))
        ).scalar_one()


class TestFailedRuns:
    async def test_a_rate_limited_model_says_so(self, db):
        orch = _orchestrator(sm=db.sm)
        _failing_synthesis(orch, _gemini(429))

        events = await _run(orch, user_id=db.user_id)

        error = events[-1]
        assert error["event"] == "error"
        assert error["data"]["code"] == "model_rate_limited"
        assert error["data"]["message"] == MODEL_BUSY_MESSAGE

    async def test_a_failed_first_question_leaves_no_empty_session(self, db):
        orch = _orchestrator(sm=db.sm)
        _failing_synthesis(orch, RuntimeError("boom"))

        events = await _run(orch, user_id=db.user_id)

        assert events[-1]["event"] == "error"
        assert await _sessions(db) == 0
        orch._vector_store.delete_session.assert_called_once_with(
            events[-1]["data"]["session_id"]
        )

    async def test_a_successful_run_keeps_its_session(self, db):
        events = await _run(_orchestrator(sm=db.sm), user_id=db.user_id)

        assert events[-1]["event"] == "complete"
        assert await _sessions(db) == 1

    async def test_a_session_with_turns_is_never_discarded(self, db):
        orch = _orchestrator(sm=db.sm)
        events = await _run(orch, user_id=db.user_id)
        session_id = events[-1]["data"]["session_id"]

        await orch._discard_if_empty(session_id)

        async with db.sm() as session:
            turns = (
                await session.execute(select(func.count(ResearchTurn.id)))
            ).scalar_one()
        assert await _sessions(db) == 1
        assert turns == 1


class TestLatency:
    async def test_complete_carries_the_run_time(self, db):
        events = await _run(_orchestrator(sm=db.sm), user_id=db.user_id)

        complete = events[-1]
        assert complete["event"] == "complete"
        assert isinstance(complete["data"]["latency_ms"], int)
        assert complete["data"]["latency_ms"] >= 0
