"""What domain code uses: ``@traced`` and the small annotation helpers.

``@traced("stage_name")`` works on sync functions, coroutines and **async
generators** (Sift's pipeline and synthesizer stream). A plain sync generator
is returned unwrapped, because its body runs after the call returns.

``inputs=`` picks the arguments to save: the default saves every argument
except handles (``self``, ``db``, ``client`` ...); ``()`` saves none.
``output=False`` saves timing only. Annotation helpers never raise.
"""

from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import Callable
from typing import Any, TypeVar

from app.observability import tracing

logger = logging.getLogger("sift.trace")

F = TypeVar("F", bound=Callable[..., Any])

ALL_ARGS = "__all__"
SKIPPED_ARGS = frozenset(
    {
        "self",
        "cls",
        "user",
        "current_user",
        "db",
        "session",
        "client",
        "redis",
        "request",
        "embedder",
        "vector_store",
        "registry",
    }
)


def _bound_inputs(
    sig: inspect.Signature | None, wanted: Any, args: tuple, kwargs: dict
) -> dict[str, Any]:
    if sig is None or wanted == ():
        return {}
    try:
        bound = sig.bind_partial(*args, **kwargs)
    except TypeError:
        return {}
    out: dict[str, Any] = {}
    for name, value in bound.arguments.items():
        param = sig.parameters.get(name)
        if param is not None and param.kind is inspect.Parameter.VAR_KEYWORD:
            items = value.items()
        else:
            items = [(name, value)]
        for key, val in items:
            if wanted == ALL_ARGS:
                if key not in SKIPPED_ARGS:
                    out[key] = val
            elif key in wanted:
                out[key] = val
    return out


def traced(
    name: str | None = None,
    *,
    inputs: Any = ALL_ARGS,
    output: bool = True,
    **attributes: Any,
) -> Callable[[F], F]:
    """Record each call of the decorated function as a span."""

    def decorate(fn: F) -> F:
        span_name = name or fn.__qualname__
        try:
            sig: inspect.Signature | None = inspect.signature(fn)
        except (TypeError, ValueError):
            sig = None

        if inspect.isasyncgenfunction(fn):

            @functools.wraps(fn)
            async def agen_wrapper(*args: Any, **kwargs: Any) -> Any:
                if not tracing.is_active():
                    async for item in fn(*args, **kwargs):
                        yield item
                    return
                with tracing.span(span_name, **attributes) as handle:
                    handle.set_input(**_bound_inputs(sig, inputs, args, kwargs))
                    count = 0
                    async for item in fn(*args, **kwargs):
                        count += 1
                        yield item
                    if output:
                        handle.set_attr(yielded=count)

            return agen_wrapper  # type: ignore[return-value]

        if inspect.isgeneratorfunction(fn):
            logger.debug("@traced skips sync generator %s", span_name)
            return fn

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                if not tracing.is_active():
                    return await fn(*args, **kwargs)
                with tracing.span(span_name, **attributes) as handle:
                    handle.set_input(**_bound_inputs(sig, inputs, args, kwargs))
                    result = await fn(*args, **kwargs)
                    if output:
                        handle.set_output(result=result)
                    return result

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            if not tracing.is_active():
                return fn(*args, **kwargs)
            with tracing.span(span_name, **attributes) as handle:
                handle.set_input(**_bound_inputs(sig, inputs, args, kwargs))
                result = fn(*args, **kwargs)
                if output:
                    handle.set_output(result=result)
                return result

        return sync_wrapper  # type: ignore[return-value]

    return decorate


def annotate(**attrs: Any) -> None:
    """Small facts on the running span (shown as chips in Traces-ui)."""
    try:
        tracing.current_handle().set_attr(**attrs)
    except Exception:  # pragma: no cover
        logger.debug("tracing: annotate failed", exc_info=True)


def record_input(**fields: Any) -> None:
    try:
        tracing.current_handle().set_input(**fields)
    except Exception:  # pragma: no cover
        logger.debug("tracing: record_input failed", exc_info=True)


def record_output(**fields: Any) -> None:
    try:
        tracing.current_handle().set_output(**fields)
    except Exception:  # pragma: no cover
        logger.debug("tracing: record_output failed", exc_info=True)


def mark_skipped(reason: str | None = None) -> None:
    """Mark the running span ``skipped`` with a ``skip_reason``."""
    try:
        tracing.current_handle().mark_skipped(reason)
    except Exception:  # pragma: no cover
        logger.debug("tracing: mark_skipped failed", exc_info=True)


def keep_trace() -> None:
    """Save the running trace even if it calls no LLM and does not fail."""
    trace = tracing.current_trace()
    if trace is not None:
        trace.keep = True


def annotate_trace(**attrs: Any) -> None:
    """Trace-level attributes (``user_id``, ``session_id`` ...)."""
    try:
        trace = tracing.current_trace()
        if trace is not None and not trace.finished:
            trace.annotate(**attrs)
    except Exception:  # pragma: no cover
        logger.debug("tracing: annotate_trace failed", exc_info=True)


def set_summary(**facts: Any) -> None:
    """Service facts shown next to the totals (``sources_used``, ``cached`` ...)."""
    try:
        trace = tracing.current_trace()
        if trace is not None and not trace.finished:
            trace.summary_extra.update(
                {
                    k: v
                    for k, v in facts.items()
                    if v is None or isinstance(v, (str, int, float, bool))
                }
            )
    except Exception:  # pragma: no cover
        logger.debug("tracing: set_summary failed", exc_info=True)


def current_trace_id() -> str | None:
    trace = tracing.current_trace()
    return trace.trace_id if trace is not None else None
