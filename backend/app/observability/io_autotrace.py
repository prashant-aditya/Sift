"""Record every database query, outgoing HTTP call and Redis command.

``install()`` (dev only, idempotent) hooks the three libraries once, so code
that uses them needs no tracing of its own:

=============  ==============================================================
SQLAlchemy     engine events around each query. Added up on the running step
               as ``db_queries`` / ``db_ms``, with the SQL text of the first
               20 (never the parameters).
httpx          ``Client.send`` / ``AsyncClient.send``: one ``http <host>`` step
               per request, with method, path, query, status and size. Headers
               and bodies are not saved. Calls inside ``llm_call`` are skipped:
               that step already has them.
redis.asyncio  ``Redis.execute_command`` and ``Pipeline.execute``: added up as
               ``redis_calls`` / ``redis_ms``. Celery's own broker traffic uses
               the sync client and is not counted.
=============  ==============================================================

With no trace running, each hook does one ContextVar lookup and nothing else.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Callable
from typing import Any

from app.observability import llm_tracing, trace_capture, tracing
from app.observability.llm_autotrace import patch_method

logger = logging.getLogger("sift.trace")

_T0 = "_sift_trace_t0"
# Query parameters that carry credentials in public APIs, besides the names
# trace_capture already redacts (api_key, token, secret ...).
_SECRET_PARAMS = frozenset({"key", "auth", "sig", "signature", "code", "appid"})
_listening = False


# ---------------------------------------------------------------------------
# SQLAlchemy
# ---------------------------------------------------------------------------


def _before_query(
    conn: Any, cursor: Any, statement: Any, params: Any, context: Any, many: Any
) -> None:
    if context is not None and tracing.is_active():
        setattr(context, _T0, time.perf_counter())


def _after_query(
    conn: Any, cursor: Any, statement: Any, params: Any, context: Any, many: Any
) -> None:
    started = getattr(context, _T0, None)
    trace = tracing.current_trace()
    if started is None or trace is None:
        return
    try:
        trace.record_io(
            "db",
            (time.perf_counter() - started) * 1000,
            span_=tracing.current_span(),
            statement=" ".join(str(statement).split()),
        )
    except Exception:  # pragma: no cover
        logger.debug("tracing: query not recorded", exc_info=True)


def _install_sqlalchemy() -> list[str]:
    global _listening
    if _listening:
        return []
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    event.listen(Engine, "before_cursor_execute", _before_query)
    event.listen(Engine, "after_cursor_execute", _after_query)
    _listening = True
    return ["sqlalchemy.Engine"]


# ---------------------------------------------------------------------------
# httpx
# ---------------------------------------------------------------------------


def _query_params(request: Any) -> dict[str, str]:
    return {
        key: trace_capture.REDACTED if key.lower() in _SECRET_PARAMS else value
        for key, value in request.url.params.items()
    }


def _describe(step: Any, request: Any) -> None:
    step.set_attr(method=request.method, host=request.url.host, path=request.url.path)
    params = _query_params(request)
    if params:
        step.set_input(query=params)


def _finish(step: Any, response: Any) -> None:
    step.set_attr(status=response.status_code)
    size = response.headers.get("content-length")
    if size and size.isdigit():
        step.set_attr(response_bytes=int(size))
    if response.status_code >= 400 and step:
        step.span.status = tracing.STATUS_ERROR
        step.span.error = {
            "type": "HTTPStatus",
            "message": f"{response.status_code} {response.reason_phrase}".strip(),
        }


def _record(started: float) -> None:
    trace = tracing.current_trace()
    if trace is not None:
        trace.record_io("http", (time.perf_counter() - started) * 1000)


def _skip_http() -> bool:
    return not tracing.is_active() or llm_tracing.in_llm_call()


def _wrap_send(orig: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    def send(self: Any, request: Any, **kwargs: Any) -> Any:
        if _skip_http():
            return orig(self, request, **kwargs)
        started = time.perf_counter()
        try:
            with tracing.span(f"http {request.url.host}") as step:
                _describe(step, request)
                response = orig(self, request, **kwargs)
                _finish(step, response)
                return response
        finally:
            _record(started)

    return send


def _wrap_async_send(orig: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def send(self: Any, request: Any, **kwargs: Any) -> Any:
        if _skip_http():
            return await orig(self, request, **kwargs)
        started = time.perf_counter()
        try:
            with tracing.span(f"http {request.url.host}") as step:
                _describe(step, request)
                response = await orig(self, request, **kwargs)
                _finish(step, response)
                return response
        finally:
            _record(started)

    return send


def _install_httpx() -> list[str]:
    import httpx

    patched = []
    if patch_method(httpx.Client, "send", _wrap_send):
        patched.append("httpx.Client.send")
    if patch_method(httpx.AsyncClient, "send", _wrap_async_send):
        patched.append("httpx.AsyncClient.send")
    return patched


# ---------------------------------------------------------------------------
# redis.asyncio
# ---------------------------------------------------------------------------


def _wrap_redis(orig: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def command(self: Any, *args: Any, **kwargs: Any) -> Any:
        trace = tracing.current_trace()
        if trace is None or trace.finished:
            return await orig(self, *args, **kwargs)
        started = time.perf_counter()
        try:
            return await orig(self, *args, **kwargs)
        finally:
            trace.record_io(
                "redis",
                (time.perf_counter() - started) * 1000,
                span_=tracing.current_span(),
            )

    return command


def _install_redis() -> list[str]:
    from redis.asyncio.client import Pipeline, Redis

    patched = []
    if patch_method(Redis, "execute_command", _wrap_redis):
        patched.append("Redis.execute_command")
    if patch_method(Pipeline, "execute", _wrap_redis):
        patched.append("Pipeline.execute")
    return patched


# ---------------------------------------------------------------------------
# install / uninstall
# ---------------------------------------------------------------------------


def install() -> list[str]:
    """Hook the libraries; returns what was hooked this call."""
    patched: list[str] = []
    for step in (_install_sqlalchemy, _install_httpx, _install_redis):
        try:
            patched += step()
        except Exception:
            logger.warning("tracing: %s failed", step.__name__, exc_info=True)
    if patched:
        logger.info("tracing: recording I/O through %s", ", ".join(patched))
    return patched


def uninstall() -> None:
    """Remove the engine events (``llm_autotrace.uninstall`` undoes the rest)."""
    global _listening
    if not _listening:
        return
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    event.remove(Engine, "before_cursor_execute", _before_query)
    event.remove(Engine, "after_cursor_execute", _after_query)
    _listening = False
