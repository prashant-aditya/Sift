"""Time limits for waiting on the language model."""

from __future__ import annotations

import asyncio

import pytest

from app.core.llm_timeouts import LLMTimeoutError, with_idle_timeout, within


async def _stream(*delays_and_items: tuple[float, str]):
    for delay, item in delays_and_items:
        await asyncio.sleep(delay)
        yield item


async def _collect(stream) -> list[str]:
    return [item async for item in stream]


class TestWithIdleTimeout:
    async def test_passes_every_item_through(self):
        stream = _stream((0, "a"), (0, "b"), (0, "c"))
        got = await _collect(with_idle_timeout(stream, first_s=1, idle_s=1))
        assert got == ["a", "b", "c"]

    async def test_an_empty_stream_just_ends(self):
        got = await _collect(with_idle_timeout(_stream(), first_s=1, idle_s=1))
        assert got == []

    async def test_a_silent_start_times_out(self):
        stream = _stream((5, "never"))
        with pytest.raises(LLMTimeoutError, match="nothing for 0.05s"):
            await _collect(with_idle_timeout(stream, first_s=0.05, idle_s=1))

    async def test_a_gap_after_the_first_item_times_out(self):
        stream = _stream((0, "a"), (5, "never"))
        seen: list[str] = []
        with pytest.raises(LLMTimeoutError, match="nothing for 0.05s"):
            async for item in with_idle_timeout(stream, first_s=1, idle_s=0.05):
                seen.append(item)
        assert seen == ["a"]

    async def test_the_first_item_may_take_longer_than_the_idle_limit(self):
        stream = _stream((0.15, "slow start"), (0, "b"))
        got = await _collect(with_idle_timeout(stream, first_s=1, idle_s=0.05))
        assert got == ["slow start", "b"]

    async def test_is_a_timeout_error(self):
        assert issubclass(LLMTimeoutError, TimeoutError)

    async def test_names_what_stalled(self):
        stream = _stream((5, "never"))
        with pytest.raises(LLMTimeoutError, match="The answer"):
            await _collect(
                with_idle_timeout(stream, first_s=0.05, idle_s=1, what="The answer")
            )


class TestWithin:
    async def test_returns_the_result(self):
        async def quick() -> int:
            return 7

        assert await within(quick(), seconds=1) == 7

    async def test_a_slow_call_times_out(self):
        async def slow() -> int:
            await asyncio.sleep(5)
            return 1

        with pytest.raises(LLMTimeoutError, match="took longer than 0.05s"):
            await within(slow(), seconds=0.05, what="The call")
