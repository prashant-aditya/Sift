"""Tests for app.core.llm — provider-neutral one-shot LLM calls."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.core import llm as llm_module
from app.core.llm import LLMClient, close_truncated_json, parse_json_object


class TestParseJsonObject:
    def test_bare_object(self):
        assert parse_json_object('{"a": 1}') == {"a": 1}

    def test_fenced_object(self):
        assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}

    def test_object_inside_prose(self):
        assert parse_json_object('Sure! {"a": [1, 2]} Hope that helps.') == {
            "a": [1, 2]
        }

    @pytest.mark.parametrize("raw", ["", "   ", "not json", "[1, 2]", "{broken", None])
    def test_no_object_returns_none(self, raw):
        assert parse_json_object(raw) is None

    def test_truncated_reply_keeps_complete_items(self):
        raw = (
            '{"entities": [{"name": "Kafka", "aliases": ["k"]}, {"name": "Rab'
            'bitMQ"}], "relationships": [{"source": "Kafka", "target": '
            '"RabbitMQ"}, {"source": "Kafka", "tar'
        )
        assert parse_json_object(raw) == {
            "entities": [{"name": "Kafka", "aliases": ["k"]}, {"name": "RabbitMQ"}],
            "relationships": [{"source": "Kafka", "target": "RabbitMQ"}],
        }

    def test_truncated_inside_a_string_with_braces(self):
        raw = '{"items": [{"text": "a } tricky \\" value"}, {"text": "cut {'
        assert parse_json_object(raw) == {"items": [{"text": 'a } tricky " value'}]}


class TestCloseTruncatedJson:
    def test_complete_object_is_returned_as_is(self):
        assert close_truncated_json('noise {"a": [1]} trailing') == '{"a": [1]}'

    @pytest.mark.parametrize("raw", ["no braces", '{"a": "unterminated', "] {"])
    def test_nothing_to_salvage(self, raw):
        assert close_truncated_json(raw) is None


def _google_client(reply_text):
    client = LLMClient(provider="google", api_key="g-key", model="gemini-test")
    fake = MagicMock()
    fake.aio.models.generate_content = AsyncMock(
        return_value=MagicMock(text=reply_text)
    )
    client._client = fake
    return client, fake


class TestGoogleProvider:
    async def test_generate_json_requests_json_mime_type(self):
        client, fake = _google_client('  {"ok": true} ')
        out = await client.generate_json(system="sys", prompt="the prompt", role="t")

        assert out == {"ok": True}
        kwargs = fake.aio.models.generate_content.await_args.kwargs
        assert kwargs["model"] == "gemini-test"
        assert kwargs["contents"] == "the prompt"
        assert kwargs["config"].response_mime_type == "application/json"
        assert kwargs["config"].system_instruction == "sys"
        assert kwargs["config"].temperature == pytest.approx(0.1)

    async def test_generate_text_has_no_mime_type(self):
        client, fake = _google_client(" hello ")
        out = await client.generate_text(
            system="s", prompt="p", role="t", temperature=0.5, max_tokens=12
        )

        assert out == "hello"
        config = fake.aio.models.generate_content.await_args.kwargs["config"]
        assert config.response_mime_type is None
        assert config.max_output_tokens == 12

    async def test_empty_reply_is_empty_string(self):
        client, _ = _google_client(None)
        assert await client.generate_text(system="s", prompt="p", role="t") == ""

    async def test_unparseable_json_reply_is_none(self):
        client, _ = _google_client("I cannot do that.")
        assert await client.generate_json(system="s", prompt="p", role="t") is None

    async def test_client_is_created_lazily_with_api_key(self, monkeypatch):
        fake = MagicMock()
        fake.aio.models.generate_content = AsyncMock(return_value=MagicMock(text="x"))
        factory = MagicMock(return_value=fake)
        monkeypatch.setattr(llm_module.genai, "Client", factory)

        client = LLMClient(provider="google", api_key="g-key")
        factory.assert_not_called()
        await client.generate_text(system="s", prompt="p", role="t")
        await client.generate_text(system="s", prompt="p", role="t")

        factory.assert_called_once_with(api_key="g-key")

    def test_defaults_come_from_settings(self, monkeypatch):
        monkeypatch.setenv("LLM_PROVIDER", "NVIDIA")
        monkeypatch.setenv("NVIDIA_API_KEY", "n-key")
        monkeypatch.setenv("LLM_MODEL", "meta/test")

        client = LLMClient()

        assert client._provider == "nvidia"
        assert client._api_key == "n-key"
        assert client.model == "meta/test"


@pytest.fixture
def nvidia_transport(monkeypatch):
    """Route the client's httpx calls to a handler the test controls."""
    state: dict = {"response": httpx.Response(200, json={})}
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        state["request"] = request
        return state["response"]

    monkeypatch.setattr(
        llm_module.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    return state


class TestNvidiaProvider:
    async def test_posts_openai_compatible_chat_completion(self, nvidia_transport):
        nvidia_transport["response"] = httpx.Response(
            200, json={"choices": [{"message": {"content": " hi there "}}]}
        )
        client = LLMClient(provider="nvidia", api_key="n-key", model="meta/llama")

        out = await client.generate_text(
            system="s", prompt="p", role="t", temperature=0.3, max_tokens=99
        )

        assert out == "hi there"
        request = nvidia_transport["request"]
        assert str(request.url).endswith("/v1/chat/completions")
        assert request.headers["authorization"] == "Bearer n-key"
        body = json.loads(request.content)
        assert body["model"] == "meta/llama"
        assert body["messages"] == [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "p"},
        ]
        assert body["max_tokens"] == 99
        assert body["stream"] is False

    async def test_generate_json_parses_fenced_reply(self, nvidia_transport):
        nvidia_transport["response"] = httpx.Response(
            200,
            json={"choices": [{"message": {"content": '```json\n{"a": 2}\n```'}}]},
        )
        client = LLMClient(provider="nvidia", api_key="k", model="m")
        assert await client.generate_json(system="s", prompt="p", role="t") == {"a": 2}

    async def test_http_error_raises(self, nvidia_transport):
        nvidia_transport["response"] = httpx.Response(500, json={"error": "down"})
        client = LLMClient(provider="nvidia", api_key="k", model="m")
        with pytest.raises(httpx.HTTPStatusError):
            await client.generate_text(system="s", prompt="p", role="t")

    async def test_missing_choices_is_empty_string(self, nvidia_transport):
        client = LLMClient(provider="nvidia", api_key="k", model="m")
        assert await client.generate_text(system="s", prompt="p", role="t") == ""
