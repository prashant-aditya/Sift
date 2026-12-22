"""llm_call, usage extraction, pricing per attempt, and the SDK patches."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from google.genai import types

from app.observability import llm_autotrace, llm_tracing, pricing
from app.observability.llm_tracing import (
    extract_finish_reason,
    extract_model,
    extract_text,
    extract_usage,
    llm_call,
)
from tests.test_observability.conftest import find_spans, genai_response, running_trace


class TestExtraction:
    def test_genai_response(self):
        resp = genai_response("hi", prompt=100, out=20, thoughts=5, cached=10)
        usage = extract_usage(resp)
        assert (usage.input_tokens, usage.output_tokens) == (100, 25)
        assert (usage.cached_input_tokens, usage.reasoning_tokens) == (10, 5)
        assert extract_text(resp) == "hi"
        assert extract_finish_reason(resp) == "STOP"
        assert extract_model(resp) == "gemini-2.5-flash"
        assert extract_usage(genai_response(usage=False)) is None

    def test_thought_parts_are_not_answer_text(self):
        resp = types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(
                        parts=[
                            types.Part(text="thinking", thought=True),
                            types.Part(text="final"),
                        ]
                    )
                )
            ]
        )
        assert extract_text(resp) == "final"

    def test_openai_shapes(self):
        chat = {
            "model": "meta/llama",
            "usage": {
                "prompt_tokens": 50,
                "completion_tokens": 7,
                "prompt_tokens_details": {"cached_tokens": 5},
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
            "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        }
        usage = extract_usage(chat)
        assert (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens) == (
            50,
            7,
            5,
        )
        assert usage.reasoning_tokens == 2
        assert extract_text(chat) == "ok"
        assert extract_finish_reason(chat) == "stop"
        assert extract_model(chat) == "meta/llama"
        delta = {"choices": [{"delta": {"content": "tok"}}]}
        assert extract_text(delta) == "tok"
        responses_api = {
            "usage": {
                "input_tokens": 30,
                "output_tokens": 3,
                "input_tokens_details": {"cached_tokens": 4},
            }
        }
        assert extract_usage(responses_api).cached_input_tokens == 4

    def test_anthropic_and_langchain_shapes(self):
        anthropic = SimpleNamespace(
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=4,
                cache_read_input_tokens=90,
                cache_creation_input_tokens=5,
            ),
            content=[SimpleNamespace(text="a"), SimpleNamespace(text="b")],
            stop_reason="end_turn",
        )
        usage = extract_usage(anthropic)
        assert usage.input_tokens == 105 and usage.cache_write_tokens == 5
        assert extract_text(anthropic) == "ab"
        assert extract_finish_reason(anthropic) == "end_turn"
        langchain = SimpleNamespace(
            usage_metadata={
                "input_tokens": 12,
                "output_tokens": 3,
                "input_token_details": {"cache_read": 2},
                "output_token_details": {"reasoning": 1},
            }
        )
        usage = extract_usage(langchain)
        assert (
            usage.input_tokens,
            usage.cached_input_tokens,
            usage.reasoning_tokens,
        ) == (12, 2, 1)
        assert extract_usage(None) is None
        assert extract_usage({"nothing": 1}) is None
        assert extract_text(None) is None and extract_text("plain") == "plain"


class TestLlmCall:
    def test_record_usage_prices_the_call(self, dev_env):
        with running_trace() as trace:
            with llm_call(
                provider="google",
                model="gemini-2.5-flash",
                role="decompose",
                system="sys",
                prompt="question",
                temperature=0.1,
                max_tokens=64,
                response_model=dict,
            ) as call:
                call.record_usage(
                    1_000_000, 100_000, cached_input_tokens=200_000, raw_output="x"
                )
                call.record_result(["a", "b"])
                call.record_raw_response({"id": 1})
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        a = span["attributes"]
        expected = (800_000 * 0.30 + 200_000 * 0.03 + 100_000 * 2.50) / 1_000_000
        assert a["estimated_cost"] == pytest.approx(expected)
        assert a["priced"] is True and a["attempts"] == 1
        assert a["temperature"] == 0.1 and a["max_tokens"] == 64
        assert span["inputs"]["messages"] == [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "question"},
        ]
        assert span["inputs"]["response_model"] == "dict"
        assert span["outputs"]["result"] == ["a", "b"]
        assert span["outputs"]["attempts"][0]["source"] == "caller"
        group = trace.llm_usage()[0]
        assert group["step"] == "POST /test" and group["model"] == "gemini-2.5-flash"
        assert group["temperature"] == 0.1 and group["max_tokens"] == 64

    def test_response_with_other_model_and_unknown_price(self, dev_env):
        with running_trace() as trace:
            with llm_call(
                provider="mystery",
                model="m-1",
                role="x",
                messages=[{"role": "user", "content": "q"}],
            ) as call:
                call.record_response(
                    {
                        "model": "m-2",
                        "usage": {"prompt_tokens": 3, "completion_tokens": 1},
                    }
                )
        a = find_spans(trace.to_dict()["root"], "llm_call")[0]["attributes"]
        assert a["priced"] is False and a["model_reported"] == "m-2"
        assert trace.summary()["unpriced_calls"] == 1

    def test_failure_without_attempts_records_api_error(self, dev_env):
        with pytest.raises(TimeoutError):
            with running_trace() as trace:
                with llm_call(
                    provider="nvidia",
                    model="meta/llama-3.1-70b-instruct",
                    role="decompose",
                ):
                    raise TimeoutError("slow")
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        assert span["status"] == "error"
        assert span["outputs"]["attempts"][0]["api_error"].startswith("TimeoutError")
        assert trace.llm_usage()[0]["errors"] == 1
        assert (
            span["attributes"]["priced"] is True
        )  # nvidia catalog is $0, still priced

    def test_nested_llm_call_joins_the_running_one(self, dev_env):
        with running_trace() as trace:
            with llm_call(
                provider="google", model="gemini-2.5-pro", role="outer"
            ) as outer:
                with llm_call(provider="google", model="x", role="inner") as inner:
                    assert inner is outer
                    inner.record_usage(10, 1)
        assert len(find_spans(trace.to_dict()["root"], "llm_call")) == 1

    def test_no_attempt_is_still_a_call(self, dev_env):
        with running_trace() as trace:
            with llm_call(provider="google", model="gemini-2.5-flash", role="silent"):
                pass
        assert trace.summary()["llm_calls"] == 1
        assert trace.summary()["estimated_cost_usd"] == 0

    def test_build_messages_accepts_objects(self):
        msg = SimpleNamespace(type="human", content="hi")
        assert llm_tracing.build_messages([msg]) == [{"role": "human", "content": "hi"}]
        assert llm_tracing.build_messages() is None


# ---------------------------------------------------------------------------
# SDK patches, exercised on stand-in classes (no network)
# ---------------------------------------------------------------------------


def _chunks():
    return [
        genai_response("Hello ", prompt=50, out=1, usage=False, finish=None),
        genai_response("world", prompt=50, out=2, finish=types.FinishReason.STOP),
    ]


class FakeAsyncModels:
    fail = False

    async def generate_content(self, *, model, contents, config=None):
        if self.fail:
            raise RuntimeError("quota")
        return genai_response("decomposed", prompt=40, out=8)

    async def generate_content_stream(self, *, model, contents, config=None):
        if self.fail:
            raise RuntimeError("quota")

        async def gen():
            for c in _chunks():
                yield c

        return gen()


class FakeModels:
    def generate_content(self, *, model, contents, config=None):
        return genai_response("sync", prompt=10, out=2)

    def generate_content_stream(self, *, model, contents, config=None):
        return iter(_chunks())


@pytest.fixture
def patched():
    plan = [
        (FakeAsyncModels, "generate_content", llm_autotrace._wrap_async),
        (FakeAsyncModels, "generate_content_stream", llm_autotrace._wrap_async_stream),
        (FakeModels, "generate_content", llm_autotrace._wrap_sync),
        (FakeModels, "generate_content_stream", llm_autotrace._wrap_sync_stream),
    ]
    for cls, name, wrap in plan:
        assert llm_autotrace.patch_method(
            cls, name, lambda orig, w=wrap, n=name: w(orig, n)
        )
    yield
    llm_autotrace.uninstall()
    FakeAsyncModels.fail = False


CONFIG = types.GenerateContentConfig(
    system_instruction="be brief",
    temperature=0.2,
    max_output_tokens=99,
    thinking_config=types.ThinkingConfig(thinking_budget=0),
)


class TestAutotrace:
    def test_patched_call_becomes_attempt_of_owner(self, dev_env, patched):
        async def run():
            with running_trace() as trace:
                with llm_call(
                    provider="google", model="gemini-2.5-flash", role="decompose"
                ) as call:
                    resp = await FakeAsyncModels().generate_content(
                        model="gemini-2.5-flash", contents="q", config=CONFIG
                    )
                    call.record_result(resp.text)
            return trace

        trace = asyncio.run(run())
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        att = span["outputs"]["attempts"][0]
        assert att["source"] == "sdk"
        assert att["params"] == {
            "temperature": 0.2,
            "max_tokens": 99,
            "thinking_budget": 0,
        }
        assert att["raw_output"] == "decomposed" and att["finish_reason"] == "STOP"
        assert span["attributes"]["input_tokens"] == 40
        assert span["attributes"]["role"] == "decompose"

    def test_unowned_call_opens_its_own_llm_call(self, dev_env, patched):
        with running_trace() as trace:
            FakeModels().generate_content(model="gemini-2.5-flash", contents=["a", "b"])
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        assert span["attributes"]["role"] == "google.generate_content"
        assert span["inputs"]["messages"] == [
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
        ]

    def test_api_error_is_recorded(self, dev_env, patched):
        FakeAsyncModels.fail = True

        async def run():
            with running_trace() as trace:
                with pytest.raises(RuntimeError):
                    await FakeAsyncModels().generate_content(
                        model="gemini-2.5-flash", contents="q"
                    )
            return trace

        trace = asyncio.run(run())
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        assert span["outputs"]["attempts"][0]["api_error"] == "RuntimeError: quota"
        assert span["status"] == "error"

    def test_async_stream_in_explicit_call(self, dev_env, patched):
        async def run():
            with running_trace() as trace:
                with llm_call(
                    provider="google", model="gemini-2.5-flash", role="synthesis"
                ):
                    stream = await FakeAsyncModels().generate_content_stream(
                        model="gemini-2.5-flash", contents="q"
                    )
                    text = "".join([c.text async for c in stream])
            return trace, text

        trace, text = asyncio.run(run())
        assert text == "Hello world"
        att = find_spans(trace.to_dict()["root"], "llm_call")[0]["outputs"]["attempts"][
            0
        ]
        assert att["raw_output"] == "Hello world"
        assert att["output_tokens"] == 2 and att["finish_reason"] == "STOP"

    def test_unowned_async_stream_closes_when_consumed(self, dev_env, patched):
        async def run():
            with running_trace() as trace:
                stream = await FakeAsyncModels().generate_content_stream(
                    model="gemini-2.5-flash", contents="q"
                )
                async for _ in stream:
                    pass
            return trace

        trace = asyncio.run(run())
        span = find_spans(trace.to_dict()["root"], "llm_call")[0]
        assert "unfinished" not in span.get("attributes", {})
        assert span["attributes"]["output_tokens"] == 2

    def test_stream_not_consumed_is_finished_at_trace_end(self, dev_env, patched):
        async def run():
            with running_trace() as trace:
                await FakeAsyncModels().generate_content_stream(
                    model="gemini-2.5-flash", contents="q"
                )
            return trace

        trace = asyncio.run(run())
        att = find_spans(trace.to_dict()["root"], "llm_call")[0]["outputs"]["attempts"][
            0
        ]
        assert att["stream_incomplete"] is True

    def test_stream_error_and_aclose(self, dev_env, patched):
        FakeAsyncModels.fail = True

        async def failing():
            with running_trace() as trace:
                with pytest.raises(RuntimeError):
                    await FakeAsyncModels().generate_content_stream(
                        model="gemini-2.5-flash", contents="q"
                    )
            return trace

        trace = asyncio.run(failing())
        assert find_spans(trace.to_dict()["root"], "llm_call")[0]["status"] == "error"
        FakeAsyncModels.fail = False

        async def closing():
            with running_trace() as trace:
                with llm_call(provider="google", model="gemini-2.5-flash", role="s"):
                    stream = await FakeAsyncModels().generate_content_stream(
                        model="gemini-2.5-flash", contents="q"
                    )
                    await stream.__anext__()
                    await stream.aclose()
            return trace

        trace = asyncio.run(closing())
        att = find_spans(trace.to_dict()["root"], "llm_call")[0]["outputs"]["attempts"][
            0
        ]
        assert att["stream_incomplete"] is True and att["raw_output"] == "Hello "

    def test_sync_stream(self, dev_env, patched):
        with running_trace() as trace:
            stream = FakeModels().generate_content_stream(
                model="gemini-2.5-flash", contents="q"
            )
            assert [c.text for c in stream] == ["Hello ", "world"]
            stream.close()
        att = find_spans(trace.to_dict()["root"], "llm_call")[0]["outputs"]["attempts"][
            0
        ]
        assert att["raw_output"] == "Hello world"

    def test_no_trace_calls_straight_through(self, dev_env, patched):
        assert FakeModels().generate_content(model="m", contents="q").text == "sync"

    def test_install_patches_the_real_sdk(self, dev_env):
        from google.genai import models

        patched = llm_autotrace.install()
        assert "AsyncModels.generate_content_stream" in patched
        assert getattr(models.AsyncModels.generate_content, llm_autotrace.MARK)
        llm_autotrace.uninstall()
        assert not getattr(
            models.AsyncModels.generate_content, llm_autotrace.MARK, False
        )

    def test_genai_request_reads_config(self):
        req = llm_autotrace.genai_request(
            {
                "model": "gemini-2.5-flash",
                "contents": [
                    types.Content(
                        role="user",
                        parts=[
                            types.Part(text="look"),
                            types.Part(
                                inline_data=types.Blob(
                                    mime_type="image/png", data=b"1234"
                                )
                            ),
                        ],
                    )
                ],
                "config": {
                    "system_instruction": "sys",
                    "response_schema": dict,
                    "thinking_config": {"thinking_level": "low"},
                },
            }
        )
        assert req["messages"][0] == {"role": "system", "content": "sys"}
        assert req["messages"][1]["content"] == "look<inline_data image/png 4 bytes>"
        assert req["params"] == {"effort": "low", "response_schema": "dict"}
        assert llm_autotrace.contents_to_messages(None) == []


class TestPricing:
    def test_resolution(self):
        assert (
            pricing.resolve("google", "models/gemini-2.5-flash-preview-05-20")[0]
            == "gemini-2.5-flash"
        )
        assert (
            pricing.resolve("google", "gemini-2.5-flash-lite-001")[0]
            == "gemini-2.5-flash-lite"
        )
        assert (
            pricing.resolve("google", "gemini-2.5-pro-exp-03-25")[0] == "gemini-2.5-pro"
        )
        key, price = pricing.resolve("nvidia", "meta/llama-3.1-70b-instruct")
        assert price is not None and price.free_tier
        assert pricing.resolve(None, "who-knows")[1] is None

    def test_the_model_sift_runs_on_has_a_price(self):
        cost = pricing.cost_breakdown(
            "google",
            "gemini-3.1-flash-lite",
            input_tokens=1_000_000,
            output_tokens=1_000_000,
        )
        assert cost["cost_usd"] == pytest.approx(1.75)

    def test_long_context_rates(self):
        small = pricing.cost_breakdown(
            "google", "gemini-2.5-pro", input_tokens=100_000, output_tokens=0
        )
        big = pricing.cost_breakdown(
            "google", "gemini-2.5-pro", input_tokens=300_000, output_tokens=0
        )
        assert small["cost_usd"] == pytest.approx(0.125)
        assert big["cost_usd"] == pytest.approx(0.75) and big["long_context"]

    def test_overrides_and_changes(self, monkeypatch):
        from datetime import date

        monkeypatch.setenv(
            "LLM_PRICING_OVERRIDES", '{"my-model": {"input": 1, "output": 2}, "bad": 5}'
        )
        out = pricing.cost_breakdown(
            "acme", "my-model", input_tokens=1_000_000, output_tokens=1_000_000
        )
        assert out["cost_usd"] == pytest.approx(3.0)
        assert any(
            r["model"] == "my-model" and r["override"] for r in pricing.rate_card_rows()
        )
        monkeypatch.setenv("LLM_PRICING_OVERRIDES", "not json")
        assert pricing.overrides() == {}
        monkeypatch.setattr(
            pricing,
            "PRICE_CHANGES",
            [
                pricing.PriceChange(
                    "gemini-2.5-flash",
                    date(2999, 1, 1),
                    pricing.ModelPrice("google", 9, 9),
                )
            ],
        )
        today = pricing.cost_breakdown(
            "google", "gemini-2.5-flash", input_tokens=1_000_000
        )
        future = pricing.cost_breakdown(
            "google", "gemini-2.5-flash", input_tokens=1_000_000, when=date(2999, 6, 1)
        )
        assert today["cost_usd"] == pytest.approx(0.30)
        assert future["cost_usd"] == pytest.approx(9.0)
        row = next(
            r for r in pricing.rate_card_rows() if r["model"] == "gemini-2.5-flash"
        )
        assert row["upcoming"][0]["effective"] == "2999-01-01"

    def test_canonical_provider(self):
        assert pricing.canonical_provider("ChatGoogleGenerativeAI") == "google"
        assert pricing.canonical_provider(None, "gemini-2.5-flash") == "google"
        assert pricing.canonical_provider(None, "claude-x") == "anthropic"
        assert pricing.canonical_provider(None, "gpt-5") == "openai"
        assert pricing.canonical_provider(None, "llama") is None
        assert pricing.canonical_provider("Custom") == "custom"
