"""One log line per closed span (``TRACE_LOG_SPANS``), tagged ``sift_flow``."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.observability import trace_config

if TYPE_CHECKING:  # pragma: no cover
    from app.observability.tracing import Span, Trace

logger = logging.getLogger("sift.trace")


def format_duration(ms: int | float | None) -> str:
    if ms is None:
        return "?"
    if ms < 1000:
        return f"{int(ms)}ms"
    if ms < 60_000:
        return f"{ms / 1000:.2f}s"
    minutes, rest = divmod(int(ms) // 1000, 60)
    return f"{minutes}m{rest:02d}s"


def log_span_close(trace: Trace, span: Span) -> None:
    try:
        if span.depth == 0 or not trace_config.log_spans():
            return
        path = " > ".join(span.path()[1:])
        logger.info(
            "↳ %s took %s (%s)",
            path,
            format_duration(span.duration_ms),
            span.status,
            extra={"tag": "sift_flow"},
        )
    except Exception:  # pragma: no cover - logging must never fail
        pass
