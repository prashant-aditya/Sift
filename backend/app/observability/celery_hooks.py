"""Celery signals: one trace per task, linked to the request that queued it.

* ``before_task_publish`` (web process or a worker) stamps the ``sift_ids``
  header: ``origin_trace_id`` (the **first** trace of the chain),
  ``correlation_id``, ``parent_trace_id`` and ``user_id``. The publishing
  trace counts the queued task, which also makes the persist rule keep it.
* ``task_prerun`` opens a root named after the task (``kind=celery``).
* ``task_failure`` records the error; ``task_postrun`` closes and saves.
* ``after_setup_logger`` puts ``[<trace_id>]`` in worker log lines.

Tasks run their async code with ``asyncio.run``; the new event loop's task
copies the current context, so spans opened there join the task's trace.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from app.observability import content_apis, request_ids, trace_config, tracing

logger = logging.getLogger("sift.trace")

HEADER_IDS = "sift_ids"

_active: dict[str, tuple[tracing.Trace, bool, request_ids.CallIds]] = {}
_active_lock = threading.Lock()
_installed = False


def _task_header(task: Any, key: str) -> dict[str, Any] | None:
    req = getattr(task, "request", None)
    value = getattr(req, key, None)
    if value is None:
        headers = getattr(req, "headers", None) or {}
        value = headers.get(key) if isinstance(headers, dict) else None
    return value if isinstance(value, dict) else None


def on_before_publish(
    sender: Any = None, headers: dict | None = None, **_: Any
) -> None:
    try:
        trace = tracing.current_trace()
        if trace is None or trace.finished or headers is None:
            return
        origin, correlation = tracing.chain_ids(trace)
        headers[HEADER_IDS] = {
            "origin_trace_id": origin,
            "correlation_id": correlation,
            "parent_trace_id": trace.trace_id,
            "user_id": trace.attributes.get("user_id"),
        }
        task_id = headers.get("id")
        trace.note_queued_task(str(sender), task_id)
        handle = tracing.current_handle()
        if handle:
            queued = list(handle.span.attributes.get("queued_tasks") or [])
            queued.append(f"{sender}:{str(task_id or '')[:8]}")
            handle.set_attr(queued_tasks=queued)
    except Exception:
        logger.debug("tracing: before_task_publish failed", exc_info=True)


def on_prerun(
    sender: Any = None,
    task_id: str | None = None,
    task: Any = None,
    args: Any = None,
    kwargs: Any = None,
    **_: Any,
) -> None:
    if task is None or not task_id or not trace_config.tracing_enabled():
        return
    try:
        name = getattr(task, "name", None) or str(sender)
        content_type, persist, registered = content_apis.task_info(name)
        if not content_apis.in_scope(persist, registered, trace_config.scope()):
            return
        ids = _task_header(task, HEADER_IDS) or {}
        call = request_ids.begin(None)
        attributes: dict[str, Any] = {
            "kind": "celery",
            "task_name": name,
            "task_id": task_id,
        }
        origin = ids.get("origin_trace_id")
        if origin:
            attributes["origin_trace_id"] = origin
        parent = ids.get("parent_trace_id")
        if parent and parent != origin:
            attributes["parent_trace_id"] = parent
        if ids.get("user_id"):
            attributes["user_id"] = ids["user_id"]
        retries = getattr(getattr(task, "request", None), "retries", 0) or 0
        if retries:
            attributes["retries"] = retries
        trace, owner = tracing.begin_trace(
            name,
            content_type=content_type,
            persist=persist,
            attributes=attributes,
            correlation_id=ids.get("correlation_id"),
            trace_id=call.trace_id,
        )
        if trace is None:
            request_ids.end(call)
            return
        if owner:
            fields: dict[str, Any] = {}
            if args:
                fields["args"] = list(args)
            if kwargs:
                fields["kwargs"] = dict(kwargs)
            tracing.SpanHandle(trace.root, trace).set_input(**fields)
        with _active_lock:
            _active[task_id] = (trace, owner, call)
    except Exception:
        logger.debug("tracing: task_prerun failed", exc_info=True)


def on_failure(
    task_id: str | None = None, exception: BaseException | None = None, **_: Any
) -> None:
    with _active_lock:
        entry = _active.get(task_id or "")
    if entry is None or exception is None:
        return
    trace, owner, _call = entry
    if owner:
        tracing.SpanHandle(trace.root, trace).set_error(exception)


def on_postrun(
    task_id: str | None = None,
    retval: Any = None,
    state: str | None = None,
    **_: Any,
) -> None:
    with _active_lock:
        entry = _active.pop(task_id or "", None)
    if entry is None:
        return
    trace, owner, call = entry
    try:
        if owner:
            trace.annotate(task_state=state)
            root = tracing.SpanHandle(trace.root, trace)
            if state == "RETRY" and isinstance(retval, BaseException):
                root.set_error(retval)
            elif isinstance(retval, BaseException):
                if trace.root.status == tracing.STATUS_OK:
                    root.set_error(retval)
            elif retval is not None:
                root.set_output(result=retval)
            tracing.end_trace(trace)
            tracing.flush(trace)
    except Exception:
        logger.debug("tracing: task_postrun failed", exc_info=True)
    finally:
        request_ids.end(call)


def add_call_ids_to_format(logger: Any = None, **_: Any) -> None:
    """Insert ``%(call_ids)s`` before the message in worker log formats."""
    for handler in getattr(logger, "handlers", None) or []:
        fmt = handler.formatter
        current = getattr(fmt, "_fmt", None)
        if not current or "%(call_ids)" in current or "%(message)s" not in current:
            continue
        updated = current.replace("%(message)s", "%(call_ids)s %(message)s")
        fmt._fmt = updated
        style = getattr(fmt, "_style", None)
        if style is not None:
            style._fmt = updated


def install() -> None:
    """Connect the signals (idempotent)."""
    global _installed
    if _installed:
        return
    from celery import signals

    request_ids.install_log_record_factory()
    signals.before_task_publish.connect(
        on_before_publish, weak=False, dispatch_uid="sift_trace_publish"
    )
    signals.task_prerun.connect(on_prerun, weak=False, dispatch_uid="sift_trace_prerun")
    signals.task_failure.connect(
        on_failure, weak=False, dispatch_uid="sift_trace_failure"
    )
    signals.task_postrun.connect(
        on_postrun, weak=False, dispatch_uid="sift_trace_postrun"
    )
    signals.after_setup_logger.connect(
        add_call_ids_to_format, weak=False, dispatch_uid="sift_trace_log"
    )
    signals.after_setup_task_logger.connect(
        add_call_ids_to_format, weak=False, dispatch_uid="sift_trace_task_log"
    )
    _installed = True
