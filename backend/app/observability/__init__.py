"""LLM tracing for Sift: step tree, prompts and answers, tokens, cost.

Dev-only (``APP_ENV=development``). See ``backend/docs/TRACING.md``.

What domain code uses::

    from app.observability import traced, llm_call, annotate, set_summary

    @traced("rerank", inputs=("query", "top_k"))
    async def rerank(query, chunks, top_k): ...

    with llm_call(provider="google", model=m, role="synthesis", messages=msgs) as call:
        resp = await client.aio.models.generate_content(...)
"""

from __future__ import annotations

from app.observability import request_ids, trace_config
from app.observability.decorators import (
    annotate,
    annotate_trace,
    current_trace_id,
    keep_trace,
    mark_skipped,
    record_input,
    record_output,
    set_summary,
    traced,
)
from app.observability.llm_tracing import llm_call
from app.observability.tracing import bind_background, span, with_context

__all__ = [
    "annotate",
    "annotate_trace",
    "bind_background",
    "current_trace_id",
    "install",
    "keep_trace",
    "llm_call",
    "mark_skipped",
    "record_input",
    "record_output",
    "set_summary",
    "span",
    "traced",
    "with_context",
]


def install() -> list[str]:
    """Stamp call ids on log records; in dev, also record LLM SDK calls,
    database queries, outgoing HTTP calls and Redis commands. Idempotent."""
    request_ids.install_log_record_factory()
    if not trace_config.is_dev_env():
        return []
    from app.observability import io_autotrace, llm_autotrace

    return llm_autotrace.install() + io_autotrace.install()
