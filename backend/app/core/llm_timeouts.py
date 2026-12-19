"""Time limits for waiting on the language model.

A slow or "thinking" model can stay silent for minutes. Without a limit the
research stream just hangs, so every wait for the model has one, and a stall
becomes a clear error instead.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

TIMEOUT_MESSAGE = (
    "The AI model took too long to answer. Please try again, "
    "or switch to a faster model (LLM_MODEL)."
)


class LLMTimeoutError(TimeoutError):
    """The model did not answer, or stopped answering, within the time limit."""


async def with_idle_timeout(
    stream: AsyncIterator[T],
    *,
    first_s: float,
    idle_s: float,
    what: str = "model response",
) -> AsyncIterator[T]:
    """Yield from ``stream``, failing if it goes quiet.

    The first item may take up to ``first_s`` (models often think before the
    first token); after that no gap between items may exceed ``idle_s``.
    """
    iterator = stream.__aiter__()
    limit = first_s
    while True:
        try:
            item = await asyncio.wait_for(iterator.__anext__(), timeout=limit)
        except StopAsyncIteration:
            return
        except asyncio.TimeoutError as exc:
            aclose = getattr(iterator, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception:  # noqa: BLE001 - already failing; just clean up
                    logger.debug("Closing a stalled stream failed", exc_info=True)
            raise LLMTimeoutError(f"{what} gave nothing for {limit:g}s") from exc
        limit = idle_s
        yield item


async def within(awaitable, *, seconds: float, what: str = "model call"):  # type: ignore[no-untyped-def]
    """Await ``awaitable``, raising ``LLMTimeoutError`` after ``seconds``."""
    try:
        return await asyncio.wait_for(awaitable, timeout=seconds)
    except asyncio.TimeoutError as exc:
        raise LLMTimeoutError(f"{what} took longer than {seconds:g}s") from exc
