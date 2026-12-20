"""One source search that never raises, shared by the research pipeline and
the agent tools."""

from __future__ import annotations

import logging
import time
from typing import Any

from app.observability import span
from app.sources.base import SourceAdapter, SourceError

logger = logging.getLogger(__name__)


async def safe_search(
    adapter: SourceAdapter,
    query: str,
    max_results: int,
) -> dict[str, Any]:
    """Run one adapter search; never raises.

    Returns ``{"source", "results", "error", "latency_ms"}``.  A
    :class:`SourceError` (blocked, rate-limited, timed out) becomes its
    short message; anything else is logged with a stack trace.
    """
    started = time.perf_counter()
    with span(
        f"search:{adapter.name}",
        inputs={"query": query, "max_results": max_results},
    ) as step:
        try:
            results = await adapter.search(query, max_results=max_results)
        except SourceError as exc:
            step.set_error(exc)
            logger.warning("Source '%s' failed: %s", adapter.name, exc)
            error: str | None = str(exc) or "failed"
            results = []
        except Exception as exc:
            step.set_error(exc)
            logger.exception("Source '%s' crashed for query '%s'", adapter.name, query)
            error = str(exc) or type(exc).__name__
            results = []
        else:
            error = None
            step.set_attr(results=len(results))
            step.set_output(titles=[r.title for r in results])
        return {
            "source": adapter.name,
            "results": results,
            "error": error,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
