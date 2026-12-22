"""The fallback model: when Gemini fails, model calls retry on NVIDIA.

Covers every place the backend calls a model: ``LLMClient`` (agents, entity
extraction), ``QueryAnalyzer`` (question split), ``Synthesizer`` (the
streamed answer) and the follow-up summarizer in ``ContextManager``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google.genai import errors as genai_errors

from app.agents.base import MODEL_CALL_TIMEOUT_S
from app.config import get_settings
from app.core import context_manager as context_module
from app.core import llm as llm_module
from app.core.context_manager import ContextManager
from app.core.llm import (
    FallbackModel,
    LLMClient,
    fallback_model,
    nvidia_options,
    start_limit,
)
from app.core.llm_timeouts import LLMTimeoutError
from app.core.query_analyzer import QueryAnalyzer
from app.core.synthesizer import Synthesizer
from tests.test_core.test_synthesizer import _make_chunk

FALLBACK = "nvidia/nemotron-3.5-lightning-30b-a3b"


def quota_error() -> genai_errors.ClientError:
    """What Gemini's free tier raises when its quota runs out."""
    return genai_errors.ClientError(
        429,
        {
            "error": {
                "code": 429,
                "message": "You exceeded your current quota",
                "status": "RESOURCE_EXHAUSTED",
            }
        },
    )


@pytest.fixture
def keys(monkeypatch):
    """Both keys set: Gemini is the main model, NVIDIA the fallback."""
    monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
    monkeypatch.setenv("NVIDIA_API_KEY", "n-key")


@pytest.fixture
def nvidia(monkeypatch):
    """Answers NVIDIA calls: a JSON reply, or an SSE stream when asked to stream."""
    state: dict = {
        "requests": [],
        "reply": "fallback reply",
        "tokens": ["Fallback ", "answer ", "[1]."],
        "status": 200,
    }
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        state["requests"].append(body)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={"error": "down"})
        if body.get("stream"):
            events = "".join(
                f"data: {json.dumps({'choices': [{'delta': {'content': t}}]})}\n\n"
                for t in state["tokens"]
            )
            return httpx.Response(
                200,
                content=(events + "data: [DONE]\n\n").encode(),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": state["reply"]}}]}
        )

    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    return state


async def _stream(tokens: list[str], *, delay: float = 0.0, fail_after: bool = False):
    """A Gemini-like stream of chunks with ``.text``."""
    for token in tokens:
        if delay:
            await asyncio.sleep(delay)
        yield MagicMock(text=token)
    if fail_after:
        raise quota_error()


async def _collect(stream: AsyncIterator[str]) -> str:
    return "".join([t async for t in stream])


class TestFallbackModel:
    def test_needs_an_nvidia_key(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
        assert fallback_model(provider="google", model="gemini-x") is None

    def test_configured_by_default_when_the_key_is_set(self, keys):
        assert fallback_model(provider="google", model="gemini-x") == FallbackModel(
            provider="nvidia", model=FALLBACK, api_key="n-key"
        )

    def test_an_empty_provider_turns_it_off(self, keys, monkeypatch):
        monkeypatch.setenv("LLM_FALLBACK_PROVIDER", "")
        assert fallback_model(provider="google", model="gemini-x") is None

    def test_never_falls_back_to_the_main_model_itself(self, keys):
        assert fallback_model(provider="nvidia", model=FALLBACK) is None
        assert fallback_model(provider="nvidia", model="other/model") is not None

    def test_the_main_model_gets_less_time_to_start(self, keys, monkeypatch):
        fb = fallback_model(provider="google", model="gemini-x")
        assert start_limit(60, None) == 60
        assert start_limit(60, fb) == 8
        monkeypatch.setenv("LLM_FALLBACK_AFTER_S", "5")
        get_settings.cache_clear()
        assert start_limit(60, fb) == 5
        assert start_limit(3, fb) == 3

    def test_nvidia_reasoning_models_are_asked_not_to_think(self, monkeypatch):
        assert nvidia_options() == {
            "chat_template_kwargs": {"thinking": False, "enable_thinking": False}
        }
        monkeypatch.setenv("NVIDIA_DISABLE_THINKING", "false")
        get_settings.cache_clear()
        assert nvidia_options() == {}


class TestLLMClient:
    def _failing_gemini(self, error: Exception) -> LLMClient:
        client = LLMClient(provider="google", api_key="g-key", model="gemini-x")
        fake = MagicMock()
        fake.aio.models.generate_content = AsyncMock(side_effect=error)
        client._client = fake
        return client

    async def test_a_gemini_error_is_answered_by_the_fallback(self, keys, nvidia):
        client = self._failing_gemini(quota_error())

        out = await client.generate_text(system="s", prompt="p", role="agent_reason")

        assert out == "fallback reply"
        [body] = nvidia["requests"]
        assert body["model"] == FALLBACK
        assert body["messages"][1] == {"role": "user", "content": "p"}
        assert body["chat_template_kwargs"] == {
            "thinking": False,
            "enable_thinking": False,
        }

    async def test_a_call_that_hangs_moves_to_the_fallback(
        self, keys, nvidia, monkeypatch
    ):
        monkeypatch.setenv("LLM_FALLBACK_AFTER_S", "0.05")
        get_settings.cache_clear()

        async def hangs(**_: object) -> None:
            await asyncio.sleep(30)

        client = self._failing_gemini(quota_error())
        client._client.aio.models.generate_content = hangs

        # The agents cancel a call after 20 s; the fallback must fit in that.
        out = await asyncio.wait_for(
            client.generate_text(system="s", prompt="p", role="agent_reason"), 5
        )

        assert out == "fallback reply"

    def test_the_default_wait_leaves_agents_time_for_the_fallback(self):
        assert get_settings().llm_fallback_after_s <= MODEL_CALL_TIMEOUT_S / 2

    async def test_json_calls_fall_back_too(self, keys, nvidia):
        nvidia["reply"] = '```json\n{"confidence": 0.8}\n```'
        client = self._failing_gemini(quota_error())

        assert await client.generate_json(system="s", prompt="p", role="judge") == {
            "confidence": 0.8
        }

    async def test_without_a_fallback_the_error_raises(self, monkeypatch):
        monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
        client = self._failing_gemini(quota_error())
        with pytest.raises(genai_errors.ClientError):
            await client.generate_text(system="s", prompt="p", role="t")

    async def test_the_fallback_can_be_turned_off_per_client(self, keys, nvidia):
        client = LLMClient(
            provider="google", api_key="g-key", model="gemini-x", fallback=False
        )
        client._client = MagicMock()
        client._client.aio.models.generate_content = AsyncMock(
            side_effect=quota_error()
        )
        with pytest.raises(genai_errors.ClientError):
            await client.generate_text(system="s", prompt="p", role="t")
        assert nvidia["requests"] == []

    async def test_a_failing_fallback_raises_its_own_error(self, keys, nvidia):
        nvidia["status"] = 503
        client = self._failing_gemini(quota_error())
        with pytest.raises(httpx.HTTPStatusError):
            await client.generate_text(system="s", prompt="p", role="t")


class TestQueryAnalyzer:
    def _analyzer(self) -> QueryAnalyzer:
        return QueryAnalyzer(api_key="g-key", model="gemini-x")

    async def test_a_gemini_error_is_split_by_the_fallback(self, keys, nvidia):
        nvidia["reply"] = '["What is Raft?", "What is Paxos?"]'
        analyzer = self._analyzer()
        analyzer._client.aio.models.generate_content = AsyncMock(
            side_effect=quota_error()
        )

        assert await analyzer.decompose("Raft vs Paxos?") == [
            "What is Raft?",
            "What is Paxos?",
        ]
        assert nvidia["requests"][0]["model"] == FALLBACK

    async def test_a_slow_gemini_is_abandoned_for_the_fallback(
        self, keys, nvidia, monkeypatch
    ):
        monkeypatch.setenv("LLM_FALLBACK_AFTER_S", "0.05")
        nvidia["reply"] = '["What is Raft?"]'
        analyzer = self._analyzer()

        async def never_answers(**_kwargs):
            await asyncio.sleep(5)

        analyzer._client.aio.models.generate_content = never_answers

        assert await analyzer.decompose("What is Raft?") == ["What is Raft?"]
        assert len(nvidia["requests"]) == 1

    async def test_when_both_fail_the_question_is_searched_as_asked(self, keys, nvidia):
        nvidia["status"] = 500
        analyzer = self._analyzer()
        analyzer._client.aio.models.generate_content = AsyncMock(
            side_effect=quota_error()
        )

        assert await analyzer.decompose("Raft vs Paxos?") == ["Raft vs Paxos?"]

    async def test_nvidia_as_main_model_asks_not_to_think(self, monkeypatch, nvidia):
        monkeypatch.setenv("LLM_PROVIDER", "nvidia")
        monkeypatch.setenv("NVIDIA_API_KEY", "n-key")
        monkeypatch.setenv("LLM_MODEL", "qwen/qwen4-35b-a3b")
        nvidia["reply"] = '["a"]'

        assert await QueryAnalyzer().decompose("a?") == ["a"]
        [body] = nvidia["requests"]
        assert body["model"] == "qwen/qwen4-35b-a3b"
        assert body["chat_template_kwargs"]["thinking"] is False


class TestSynthesizer:
    @pytest.fixture
    def chunks(self):
        return [_make_chunk(text="Raft elects a leader with randomized timeouts.")]

    def _synthesizer(self) -> Synthesizer:
        return Synthesizer(api_key="g-key", model="gemini-x")

    async def test_a_gemini_error_at_the_start_streams_the_fallback(
        self, keys, nvidia, chunks
    ):
        synth = self._synthesizer()
        synth._client.aio.models.generate_content_stream = AsyncMock(
            side_effect=quota_error()
        )

        assert (
            await _collect(synth.synthesize("Raft?", chunks)) == "Fallback answer [1]."
        )
        [body] = nvidia["requests"]
        assert body["model"] == FALLBACK
        assert body["stream"] is True
        assert "Raft elects a leader" in body["messages"][1]["content"]

    async def test_a_gemini_stall_switches_after_the_fallback_wait(
        self, keys, nvidia, chunks, monkeypatch
    ):
        monkeypatch.setenv("LLM_FALLBACK_AFTER_S", "0.05")
        synth = self._synthesizer()
        synth._client.aio.models.generate_content_stream = AsyncMock(
            return_value=_stream(["late"], delay=5)
        )

        assert (
            await _collect(synth.synthesize("Raft?", chunks)) == "Fallback answer [1]."
        )

    async def test_a_failure_after_the_answer_started_raises(
        self, keys, nvidia, chunks
    ):
        synth = self._synthesizer()
        synth._client.aio.models.generate_content_stream = AsyncMock(
            return_value=_stream(["Partial "], fail_after=True)
        )

        seen: list[str] = []
        with pytest.raises(genai_errors.ClientError):
            async for token in synth.synthesize("Raft?", chunks):
                seen.append(token)
        assert seen == ["Partial "]
        assert nvidia["requests"] == []

    async def test_without_a_fallback_gemini_keeps_its_full_wait(
        self, monkeypatch, chunks
    ):
        monkeypatch.setenv("GOOGLE_API_KEY", "g-key")
        monkeypatch.setenv("LLM_FALLBACK_AFTER_S", "0.01")
        monkeypatch.setenv("LLM_FIRST_TOKEN_TIMEOUT_S", "0.2")
        synth = self._synthesizer()
        synth._client.aio.models.generate_content_stream = AsyncMock(
            return_value=_stream(["late"], delay=5)
        )

        with pytest.raises(LLMTimeoutError, match="0.2s"):
            await _collect(synth.synthesize("Raft?", chunks))


class TestFollowUpSummary:
    async def test_a_gemini_error_is_summarized_by_the_fallback(
        self, keys, nvidia, monkeypatch
    ):
        nvidia["reply"] = "Earlier: Raft vs Paxos, Raft preferred [1]."
        gemini = MagicMock()
        gemini.aio.models.generate_content = AsyncMock(side_effect=quota_error())
        monkeypatch.setattr(
            context_module.genai, "Client", MagicMock(return_value=gemini)
        )

        summarize = ContextManager._default_summarizer()

        assert await summarize("long conversation") == (
            "Earlier: Raft vs Paxos, Raft preferred [1]."
        )
        [body] = nvidia["requests"]
        assert body["model"] == FALLBACK
        assert body["messages"][1]["content"] == "long conversation"
