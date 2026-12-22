"""Core tracing: ``Trace``, ``Span``, the two ContextVars and the lifecycle.

Two rules hold everywhere:

1. **No running trace means no work.** Every helper does one ContextVar lookup
   and calls straight through, so shared code can be decorated freely.
2. **Tracing never breaks a request.** Every capture, log and save is wrapped in
   ``try/except``; the worst case is a warning and a missing trace.

Domain code should not use this module directly: use ``@traced``, ``llm_call``,
``annotate`` and friends from :mod:`app.observability`.
"""

from __future__ import annotations

import contextvars
import inspect
import logging
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any

from app.observability import request_ids, span_log, trace_capture, trace_config

logger = logging.getLogger("sift.trace")

STATUS_OK = "ok"
STATUS_ERROR = "error"
STATUS_SKIPPED = "skipped"

PERSIST_LLM = "llm"
PERSIST_CONTENT = "content"
# Always saved, but as a "quick read" with its own retention limit, so the
# many small page loads never push out research runs.
PERSIST_LIGHT = "light"
PERSIST_ALWAYS = "always"
_PERSIST_RANK = {
    PERSIST_LLM: 0,
    PERSIST_CONTENT: 1,
    PERSIST_LIGHT: 2,
    PERSIST_ALWAYS: 3,
}

# Every service must use the same edges: merge_llm_usage skips other lengths.
LATENCY_EDGES_MS = (250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 64000, 128000)
TRACEBACK_CHARS = 4000
ERROR_MESSAGE_CHARS = 2000
SLOWEST_SPANS = 5
# SQL statements listed on one step (the count and time cover all of them).
MAX_STATEMENTS_PER_SPAN = 20
STATEMENT_CHARS = 500

_RESERVED_KEYS = {
    "trace_id",
    "correlation_id",
    "endpoint",
    "content_type",
    "started_at",
    "duration_ms",
    "status",
    "capture_level",
    "dropped_spans",
    "span_count",
    "summary",
    "llm_usage",
    "root",
    "folder",
    "slowest",
    "light",
}

_current_trace: ContextVar[Trace | None] = ContextVar("sift_trace", default=None)
_current_span: ContextVar[Span | None] = ContextVar("sift_span", default=None)


def utc_now_iso() -> str:
    """UTC, milliseconds, trailing ``Z`` (sorts as text)."""
    now = datetime.now(timezone.utc)
    return now.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def latency_bucket(ms: float) -> int:
    for i, edge in enumerate(LATENCY_EDGES_MS):
        if ms <= edge:
            return i
    return len(LATENCY_EDGES_MS)


def _safe_reset(var: ContextVar, token: Token, fallback: Any) -> None:
    """Reset a ContextVar; fall back to ``set`` when in another Context."""
    try:
        var.reset(token)
    except (ValueError, RuntimeError):
        var.set(fallback)


def _scalar_key(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


# ---------------------------------------------------------------------------
# Span
# ---------------------------------------------------------------------------


class Span:
    """One step of a trace."""

    __slots__ = (
        "name",
        "seq",
        "span_id",
        "parent",
        "parent_id",
        "depth",
        "started_at",
        "t0",
        "duration_ms",
        "status",
        "inputs",
        "outputs",
        "attributes",
        "error",
        "children",
    )

    def __init__(self, name: str, *, seq: int, parent: Span | None) -> None:
        self.name = name
        self.seq = seq
        self.span_id = uuid.uuid4().hex[:12]
        self.parent = parent
        self.parent_id = parent.span_id if parent is not None else None
        self.depth: int = parent.depth + 1 if parent is not None else 0
        self.started_at = utc_now_iso()
        self.t0 = time.perf_counter()
        self.duration_ms: int | None = None
        self.status = STATUS_OK
        self.inputs: dict[str, Any] = {}
        self.outputs: dict[str, Any] = {}
        self.attributes: dict[str, Any] = {}
        self.error: dict[str, Any] | None = None
        self.children: list[Span] = []

    def finish(self) -> None:
        if self.duration_ms is None:
            self.duration_ms = int((time.perf_counter() - self.t0) * 1000)

    def elapsed_ms(self) -> int:
        if self.duration_ms is not None:
            return self.duration_ms
        return int((time.perf_counter() - self.t0) * 1000)

    def path(self) -> list[str]:
        names: list[str] = []
        node: Span | None = self
        while node is not None:
            names.append(node.name)
            node = node.parent
        return list(reversed(names))

    def seq_path(self) -> list[int]:
        seqs: list[int] = []
        node: Span | None = self
        while node is not None and node.parent is not None:
            seqs.append(node.seq)
            node = node.parent
        return list(reversed(seqs))

    def walk(self) -> Iterator[Span]:
        yield self
        for child in list(self.children):
            yield from child.walk()

    def to_dict(self, *, with_children: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name,
            "seq": self.seq,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "depth": self.depth,
            "started_at": self.started_at,
            "duration_ms": self.elapsed_ms(),
            "status": self.status,
        }
        if self.inputs:
            out["inputs"] = dict(self.inputs)
        if self.outputs:
            out["outputs"] = dict(self.outputs)
        attributes = dict(self.attributes)
        if self.duration_ms is None:
            attributes["unfinished"] = True
        if attributes:
            out["attributes"] = attributes
        if self.error:
            out["error"] = dict(self.error)
        if with_children and self.children:
            out["children"] = [c.to_dict() for c in list(self.children)]
        return out


# ---------------------------------------------------------------------------
# Handles
# ---------------------------------------------------------------------------


class SpanHandle:
    """What ``span()`` yields: a narrow, never-raising API over a ``Span``."""

    __slots__ = ("span", "trace")

    def __init__(self, span: Span, trace: Trace) -> None:
        self.span = span
        self.trace = trace

    def __bool__(self) -> bool:
        return True

    @property
    def span_id(self) -> str:
        return self.span.span_id

    def set_input(self, **fields: Any) -> None:
        if fields and self.trace.capture_level != "off":
            try:
                captured = trace_capture.capture_fields(
                    fields, level=self.trace.capture_level
                )
                self.span.inputs.update(captured)
            except Exception:  # pragma: no cover
                logger.debug("tracing: set_input failed", exc_info=True)

    def set_output(self, **fields: Any) -> None:
        if fields and self.trace.capture_level != "off":
            try:
                captured = trace_capture.capture_fields(
                    fields, level=self.trace.capture_level
                )
                self.span.outputs.update(captured)
            except Exception:  # pragma: no cover
                logger.debug("tracing: set_output failed", exc_info=True)

    def set_attr(self, **attrs: Any) -> None:
        for key, value in attrs.items():
            try:
                if trace_capture.is_secret_key(key):
                    value = trace_capture.REDACTED
                elif isinstance(value, str):
                    value = trace_capture.truncate_text(value)
                elif not (value is None or isinstance(value, (bool, int, float))):
                    value = trace_capture.capture(value, level="full")
                self.span.attributes[key] = value
            except Exception:  # pragma: no cover
                logger.debug("tracing: set_attr failed", exc_info=True)

    def set_error(self, exc: BaseException) -> None:
        try:
            self.span.status = STATUS_ERROR
            self.span.error = error_dict(exc)
        except Exception:  # pragma: no cover
            logger.debug("tracing: set_error failed", exc_info=True)

    def mark_skipped(self, reason: str | None = None) -> None:
        self.span.status = STATUS_SKIPPED
        if reason:
            self.span.attributes["skip_reason"] = str(reason)[:500]


class _NoopSpan:
    """Yielded when no trace is running or the span limit is reached."""

    span = None
    trace = None
    span_id = None

    def __bool__(self) -> bool:
        return False

    def set_input(self, **fields: Any) -> None:
        return None

    def set_output(self, **fields: Any) -> None:
        return None

    def set_attr(self, **attrs: Any) -> None:
        return None

    def set_error(self, exc: BaseException) -> None:
        return None

    def mark_skipped(self, reason: str | None = None) -> None:
        return None


NOOP_SPAN = _NoopSpan()


def error_dict(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, GeneratorExit):
        return {
            "type": "GeneratorExit",
            "message": "stream closed before it finished (client disconnected?)",
        }
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return {
        "type": type(exc).__name__,
        "message": str(exc)[:ERROR_MESSAGE_CHARS],
        "traceback": tb[-TRACEBACK_CHARS:],
    }


# ---------------------------------------------------------------------------
# Trace
# ---------------------------------------------------------------------------


class Trace:
    """The record of one unit of work: a span tree plus totals."""

    def __init__(
        self,
        name: str,
        *,
        trace_id: str | None = None,
        content_type: str | None = None,
        persist: str = PERSIST_LLM,
        correlation_id: str | None = None,
        attributes: dict[str, Any] | None = None,
    ) -> None:
        self.trace_id = trace_id or uuid.uuid4().hex
        self.correlation_id = correlation_id
        self.endpoint = name
        self.content_type = content_type or "other"
        self.persist = persist if persist in _PERSIST_RANK else PERSIST_LLM
        self.capture_level = trace_config.capture_level()
        self.max_spans = trace_config.max_spans()
        self.started_at = utc_now_iso()
        self.started_dt = datetime.now(timezone.utc)
        self.attributes: dict[str, Any] = {"app_env": trace_config.app_env() or None}
        self._lock = threading.RLock()
        self._seq = 0
        self.span_count = 1
        self.dropped_spans = 0
        self.root = Span(name, seq=0, parent=None)
        self.status = STATUS_OK
        self.duration_ms: int | None = None
        self.summary_extra: dict[str, Any] = {}
        self._usage: dict[tuple, dict[str, Any]] = {}
        # kind ("db", "http", "redis") -> [calls, milliseconds]
        self._io: dict[str, list[float]] = {}
        self.light = False
        self.queued_tasks: list[dict[str, Any]] = []
        self.keep = False
        self.finished = False
        self.persist_decision: bool | None = None
        self.folder: str | None = None
        self._finalizers: list[Callable[[], None]] = []
        self._context_tokens: tuple[Token, Token] | None = None
        if attributes:
            self.annotate(**attributes)

    # -- structure ---------------------------------------------------------

    def new_span(self, name: str, parent: Span) -> Span | None:
        """Create and attach a child of ``parent``; ``None`` past the limit."""
        with self._lock:
            if self.finished:
                return None
            if self.span_count >= self.max_spans:
                self.dropped_spans += 1
                return None
            self._seq += 1
            self.span_count += 1
            new = Span(name, seq=self._seq, parent=parent)
            parent.children.append(new)
            return new

    def annotate(self, **attrs: Any) -> None:
        """Trace-level attributes; spread at the top level of the document."""
        for key, value in attrs.items():
            if key in _RESERVED_KEYS:
                continue
            if trace_capture.is_secret_key(key):
                value = trace_capture.REDACTED
            elif not (value is None or isinstance(value, (str, bool, int, float))):
                value = trace_capture.capture(value, level="full")
            self.attributes[key] = value

    def add_finalizer(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._finalizers.append(fn)

    def note_queued_task(self, task_name: str, task_id: str | None) -> None:
        with self._lock:
            self.queued_tasks.append({"task_name": task_name, "task_id": task_id})

    def adopt(
        self,
        *,
        content_type: str | None,
        persist: str,
        correlation_id: str | None,
        attributes: dict[str, Any] | None,
    ) -> None:
        """Merge an inner ``begin_trace`` into this running trace."""
        if attributes:
            self.annotate(
                **{k: v for k, v in attributes.items() if k not in self.attributes}
            )
        if self.correlation_id is None and correlation_id:
            self.correlation_id = correlation_id
        if content_type and self.content_type == "other":
            self.content_type = content_type
        if _PERSIST_RANK.get(persist, 0) > _PERSIST_RANK.get(self.persist, 0):
            self.persist = persist

    # -- database, HTTP and Redis totals -----------------------------------

    def record_io(
        self,
        kind: str,
        ms: float,
        *,
        span_: Span | None = None,
        statement: str | None = None,
    ) -> None:
        """Count one database query, HTTP call or Redis command.

        Queries and Redis commands are added up on the step that made them
        (``db_queries``, ``db_ms``) instead of getting a step each: one page
        load can make dozens, and steps are limited.
        """
        with self._lock:
            if self.finished:
                return
            total = self._io.setdefault(kind, [0, 0.0])
            total[0] += 1
            total[1] += ms
            if span_ is None:
                return
            calls_key, ms_key = _IO_KEYS[kind]
            attrs = span_.attributes
            attrs[calls_key] = int(attrs.get(calls_key) or 0) + 1
            attrs[ms_key] = round(float(attrs.get(ms_key) or 0.0) + ms, 1)
            if statement and self.capture_level == "full":
                listed = attrs.setdefault("db_statements", [])
                if len(listed) < MAX_STATEMENTS_PER_SPAN:
                    listed.append(
                        {
                            "sql": trace_capture.truncate_text(
                                statement, STATEMENT_CHARS
                            ),
                            "ms": round(ms, 1),
                        }
                    )

    # -- LLM cost roll-up --------------------------------------------------

    def record_llm_usage(
        self,
        *,
        step: str,
        role: str | None,
        provider: str | None,
        model: str | None,
        temperature: Any = None,
        max_tokens: Any = None,
        effort: Any = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_input_tokens: int = 0,
        cache_write_tokens: int = 0,
        reasoning_tokens: int = 0,
        cost_usd: float = 0.0,
        duration_ms: int = 0,
        error: bool = False,
        priced: bool = True,
    ) -> None:
        key = (
            step,
            role,
            provider,
            model,
            _scalar_key(temperature),
            _scalar_key(max_tokens),
            _scalar_key(effort),
        )
        with self._lock:
            group = self._usage.get(key)
            if group is None:
                group = _new_usage_group(*key)
                self._usage[key] = group
            group["calls"] += 1
            group["errors"] += 1 if error else 0
            group["unpriced_calls"] += 0 if priced else 1
            group["input_tokens"] += int(input_tokens or 0)
            group["output_tokens"] += int(output_tokens or 0)
            group["cached_input_tokens"] += int(cached_input_tokens or 0)
            group["cache_write_tokens"] += int(cache_write_tokens or 0)
            group["reasoning_tokens"] += int(reasoning_tokens or 0)
            group["cost_usd"] += float(cost_usd or 0.0)
            group["total_ms"] += int(duration_ms or 0)
            group["max_ms"] = max(group["max_ms"], int(duration_ms or 0))
            group["latency_hist"][latency_bucket(duration_ms or 0)] += 1

    def merge_llm_usage(
        self, groups: list[dict[str, Any]], *, step_prefix: str = ""
    ) -> None:
        """Add usage groups that another service reported (``X-LLM-Usage``)."""
        for g in groups or []:
            try:
                key = (
                    f"{step_prefix}{g.get('step')}",
                    g.get("role"),
                    g.get("provider"),
                    g.get("model"),
                    _scalar_key(g.get("temperature")),
                    _scalar_key(g.get("max_tokens")),
                    _scalar_key(g.get("effort")),
                )
                with self._lock:
                    group = self._usage.get(key)
                    if group is None:
                        group = _new_usage_group(*key)
                        self._usage[key] = group
                    for field in _USAGE_SUM_FIELDS:
                        group[field] += g.get(field) or 0
                    group["max_ms"] = max(group["max_ms"], int(g.get("max_ms") or 0))
                    hist = g.get("latency_hist")
                    if isinstance(hist, list) and len(hist) == len(
                        group["latency_hist"]
                    ):
                        group["latency_hist"] = [
                            a + int(b or 0) for a, b in zip(group["latency_hist"], hist)
                        ]
            except Exception:
                logger.debug("tracing: bad usage group skipped", exc_info=True)

    def llm_usage(self) -> list[dict[str, Any]]:
        with self._lock:
            groups: list[dict[str, Any]] = [
                dict(g, latency_hist=list(g["latency_hist"]))
                for g in self._usage.values()
            ]
        for g in groups:
            g["cost_usd"] = round(g["cost_usd"], 8)
        groups.sort(
            key=lambda g: (-float(g["cost_usd"]), -int(g["calls"]), str(g["step"]))
        )
        return groups

    def summary(self) -> dict[str, Any]:
        totals = {
            "llm_calls": 0,
            "llm_ms": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_input_tokens": 0,
            "reasoning_tokens": 0,
            "estimated_cost_usd": 0.0,
            "unpriced_calls": 0,
        }
        with self._lock:
            groups = list(self._usage.values())
            extra = dict(self.summary_extra)
            for kind, (calls, ms) in self._io.items():
                calls_key, ms_key = _IO_KEYS[kind]
                extra[calls_key] = int(calls)
                extra[ms_key] = int(round(ms))
        for g in groups:
            totals["llm_calls"] += g["calls"]
            totals["llm_ms"] += g["total_ms"]
            totals["input_tokens"] += g["input_tokens"]
            totals["output_tokens"] += g["output_tokens"]
            totals["cached_input_tokens"] += g["cached_input_tokens"]
            totals["reasoning_tokens"] += g["reasoning_tokens"]
            totals["estimated_cost_usd"] += g["cost_usd"]
            totals["unpriced_calls"] += g["unpriced_calls"]
        totals["estimated_cost_usd"] = round(totals["estimated_cost_usd"], 6)
        return {**extra, **totals}

    # -- serialisation -----------------------------------------------------

    def _head(self) -> dict[str, Any]:
        head: dict[str, Any] = {
            "trace_id": self.trace_id,
            "correlation_id": self.correlation_id,
            "endpoint": self.endpoint,
            "content_type": self.content_type,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms
            if self.duration_ms is not None
            else self.root.elapsed_ms(),
            "status": self.status,
            "capture_level": self.capture_level,
            "dropped_spans": self.dropped_spans,
            "span_count": self.span_count,
        }
        for key, value in self.attributes.items():
            head.setdefault(key, value)
        if self.queued_tasks:
            head.setdefault("queued_tasks", len(self.queued_tasks))
        if self.light:
            head["light"] = True
        return head

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            doc = self._head()
            doc["summary"] = self.summary()
            doc["llm_usage"] = self.llm_usage()
            doc["root"] = self.root.to_dict()
        return doc

    def slowest(self, n: int = SLOWEST_SPANS) -> list[dict[str, Any]]:
        with self._lock:
            spans = [s for s in self.root.walk() if s is not self.root]
        spans.sort(key=lambda s: -s.elapsed_ms())
        return [{"stage": s.name, "duration_ms": s.elapsed_ms()} for s in spans[:n]]

    def index_row(self) -> dict[str, Any]:
        with self._lock:
            row = self._head()
            row.pop("capture_level", None)
            row["summary"] = self.summary()
            row["llm_usage"] = self.llm_usage()
        if self.folder:
            row["folder"] = self.folder
        row["slowest"] = self.slowest()
        return row


# kind -> (count key, milliseconds key), on steps and in the summary.
_IO_KEYS = {
    "db": ("db_queries", "db_ms"),
    "http": ("http_calls", "http_ms"),
    "redis": ("redis_calls", "redis_ms"),
}

_USAGE_SUM_FIELDS = (
    "calls",
    "errors",
    "unpriced_calls",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "cost_usd",
    "total_ms",
)


def _new_usage_group(
    step: str,
    role: Any,
    provider: Any,
    model: Any,
    temperature: Any,
    max_tokens: Any,
    effort: Any,
) -> dict[str, Any]:
    return {
        "step": step,
        "role": role,
        "provider": provider,
        "model": model,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "effort": effort,
        "calls": 0,
        "errors": 0,
        "unpriced_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "cost_usd": 0.0,
        "total_ms": 0,
        "max_ms": 0,
        "latency_hist": [0] * (len(LATENCY_EDGES_MS) + 1),
    }


# ---------------------------------------------------------------------------
# Context access
# ---------------------------------------------------------------------------


def current_trace() -> Trace | None:
    return _current_trace.get()


def current_span() -> Span | None:
    return _current_span.get()


def is_active() -> bool:
    trace = _current_trace.get()
    return trace is not None and not trace.finished


def current_handle() -> SpanHandle | _NoopSpan:
    trace, span_ = _current_trace.get(), _current_span.get()
    if trace is None or span_ is None or trace.finished:
        return NOOP_SPAN
    return SpanHandle(span_, trace)


@contextmanager
def span(
    name: str, *, inputs: dict[str, Any] | None = None, **attributes: Any
) -> Iterator[Any]:
    """Open a child span of the current span; a no-op without a trace."""
    trace, parent = _current_trace.get(), _current_span.get()
    if trace is None or parent is None:
        yield NOOP_SPAN
        return
    new = trace.new_span(name, parent)
    if new is None:
        yield NOOP_SPAN
        return
    handle = SpanHandle(new, trace)
    if inputs:
        handle.set_input(**inputs)
    if attributes:
        handle.set_attr(**attributes)
    token = _current_span.set(new)
    try:
        yield handle
    except BaseException as exc:
        handle.set_error(exc)
        raise
    finally:
        new.finish()
        _safe_reset(_current_span, token, parent)
        span_log.log_span_close(trace, new)


def open_span(name: str, **attributes: Any) -> SpanHandle | _NoopSpan:
    """Attach a span under the current one *without* making it current.

    The caller must call :func:`close_span`. Used for work that outlives the
    block that started it, such as a stream consumed later.
    """
    trace, parent = _current_trace.get(), _current_span.get()
    if trace is None or parent is None:
        return NOOP_SPAN
    new = trace.new_span(name, parent)
    if new is None:
        return NOOP_SPAN
    handle = SpanHandle(new, trace)
    if attributes:
        handle.set_attr(**attributes)
    return handle


def close_span(
    handle: SpanHandle | _NoopSpan, error: BaseException | None = None
) -> None:
    if not handle:
        return
    assert isinstance(handle, SpanHandle)
    if error is not None:
        handle.set_error(error)
    if handle.span.duration_ms is None:
        handle.span.finish()
        span_log.log_span_close(handle.trace, handle.span)


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def begin_trace(
    name: str,
    *,
    content_type: str | None = None,
    persist: str = PERSIST_LLM,
    attributes: dict[str, Any] | None = None,
    correlation_id: str | None = None,
    trace_id: str | None = None,
) -> tuple[Trace | None, bool]:
    """Start a trace and make it current; ``(trace, owner)``.

    Inside a running trace this *adopts* instead of nesting a second one and
    returns ``owner=False``, so the inner ``end_trace`` is a no-op.
    """
    if not trace_config.tracing_enabled():
        return None, False
    try:
        existing = _current_trace.get()
        if existing is not None and not existing.finished:
            existing.adopt(
                content_type=content_type,
                persist=persist,
                correlation_id=correlation_id,
                attributes=attributes,
            )
            return existing, False
        trace = Trace(
            name,
            trace_id=trace_id or request_ids.trace_id(),
            content_type=content_type,
            persist=persist,
            correlation_id=correlation_id,
            attributes=attributes,
        )
        trace._context_tokens = (
            _current_trace.set(trace),
            _current_span.set(trace.root),
        )
        return trace, True
    except Exception:
        logger.warning("tracing: begin_trace failed", exc_info=True)
        return None, False


def end_trace(
    trace: Trace | None,
    *,
    error: BaseException | None = None,
    reset_context: bool = True,
) -> None:
    """Close the root, finish pending streams and apply the persist rule."""
    if trace is None:
        return
    try:
        if trace.finished:
            return
        if error is not None:
            SpanHandle(trace.root, trace).set_error(error)
        with trace._lock:
            finalizers, trace._finalizers = list(trace._finalizers), []
        for fn in finalizers:
            try:
                fn()
            except Exception:
                logger.debug("tracing: finalizer failed", exc_info=True)
        trace.root.finish()
        trace.duration_ms = trace.root.duration_ms
        http_status = trace.attributes.get("http_status")
        failed_http = isinstance(http_status, int) and http_status >= 500
        if trace.root.status == STATUS_ERROR or failed_http:
            trace.status = STATUS_ERROR
        with trace._lock:
            trace.finished = True
        trace.light = is_light(trace)
        trace.persist_decision = should_persist(trace)
    except Exception:
        logger.warning("tracing: end_trace failed", exc_info=True)
    finally:
        if reset_context:
            unbind(trace)


def unbind(trace: Trace | None) -> None:
    """Reset the ContextVars that ``begin_trace`` set (safe to call twice)."""
    if trace is None or trace._context_tokens is None:
        return
    t_trace, t_span = trace._context_tokens
    trace._context_tokens = None
    _safe_reset(_current_span, t_span, None)
    _safe_reset(_current_trace, t_trace, None)


def _did_content_work(trace: Trace) -> bool:
    return (
        trace.summary()["llm_calls"] > 0
        or trace.status == STATUS_ERROR
        or bool(trace.queued_tasks)
    )


def is_light(trace: Trace) -> bool:
    """A quick read: registered ``light``, and it did nothing more than read.

    One that failed, called an LLM or queued a task is kept with the main runs.
    """
    return (
        trace.persist == PERSIST_LIGHT
        and not trace.keep
        and not _did_content_work(trace)
    )


def should_persist(trace: Trace) -> bool:
    """``always``, ``light`` and ``keep_trace()``; otherwise only on an LLM
    call, an error or a queued task."""
    if not trace_config.tracing_enabled():
        return False
    if trace.persist in (PERSIST_ALWAYS, PERSIST_LIGHT) or trace.keep:
        return True
    return _did_content_work(trace)


def flush(trace: Trace | None) -> str | None:
    """Save a finished trace that passed the persist rule; returns its folder."""
    if trace is None or not trace.persist_decision:
        return None
    try:
        from app.observability import trace_render, trace_sink

        folder = trace_sink.write_trace(trace)
        if trace_config.console_tree():
            logger.info("trace saved\n%s", trace_render.render_tree(trace.to_dict()))
        return folder
    except Exception:
        logger.warning(
            "tracing: could not save trace %s", trace.trace_id, exc_info=True
        )
        return None


# ---------------------------------------------------------------------------
# Threads and detached work
# ---------------------------------------------------------------------------


def run_bound(
    trace: Trace | None,
    span_: Span | None,
    fn: Callable[..., Any],
    /,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run ``fn`` with ``trace``/``span_`` as the current trace and span."""
    if trace is None:
        return fn(*args, **kwargs)
    t_trace = _current_trace.set(trace)
    t_span = _current_span.set(span_ or trace.root)
    try:
        return fn(*args, **kwargs)
    finally:
        _safe_reset(_current_span, t_span, None)
        _safe_reset(_current_trace, t_trace, None)


def with_context(
    fn: Callable[..., Any], *args: Any, **kwargs: Any
) -> Callable[[], Any]:
    """Bind ``fn`` to the current trace, for ``threading.Thread(target=...)``.

    Use only for threads joined before the request ends; a thread that
    outlives it should use :func:`bind_background`.
    """
    trace, span_ = _current_trace.get(), _current_span.get()

    def runner() -> Any:
        return run_bound(trace, span_, fn, *args, **kwargs)

    return runner


@contextmanager
def detached() -> Iterator[None]:
    """Hide the running trace, so the block can open a root of its own."""
    t_trace = _current_trace.set(None)
    t_span = _current_span.set(None)
    try:
        yield
    finally:
        _safe_reset(_current_span, t_span, None)
        _safe_reset(_current_trace, t_trace, None)


def chain_ids(trace: Trace | None) -> tuple[str | None, str | None]:
    """``(origin_trace_id, correlation_id)`` for work queued from ``trace``."""
    if trace is None:
        return None, None
    origin = trace.attributes.get("origin_trace_id") or trace.trace_id
    return origin, trace.correlation_id or origin


def bind_background(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    content_type: str = "background",
    persist: str = PERSIST_LLM,
) -> Callable[..., Any]:
    """Wrap work that outlives the request: its own root, linked by origin.

    ``fn`` may be a function (for a thread) or a coroutine function (for
    ``create_task``). Start the coroutine in a context of its own::

        run = bind_background(update, name="knowledge_update")
        loop.create_task(run(...), context=contextvars.Context())
    """
    current = _current_trace.get()
    origin, correlation = chain_ids(current)
    parent = current.trace_id if current is not None else None
    user_id = current.attributes.get("user_id") if current is not None else None
    label = name or getattr(fn, "__name__", "background")

    @contextmanager
    def root(kwargs: dict[str, Any]) -> Iterator[None]:
        ids = request_ids.begin(None)
        attributes: dict[str, Any] = {"kind": "background"}
        if origin:
            attributes["origin_trace_id"] = origin
        if parent and parent != origin:
            attributes["parent_trace_id"] = parent
        if user_id:
            attributes["user_id"] = user_id
        trace, owner = begin_trace(
            label,
            content_type=content_type,
            persist=persist,
            attributes=attributes,
            correlation_id=correlation,
            trace_id=ids.trace_id,
        )
        if trace is not None and owner and kwargs:
            SpanHandle(trace.root, trace).set_input(**kwargs)
        failure: BaseException | None = None
        try:
            yield
        except BaseException as exc:
            failure = exc
            raise
        finally:
            if owner:
                end_trace(trace, error=failure)
                flush(trace)
            request_ids.end(ids)

    if inspect.iscoroutinefunction(fn):

        async def async_runner(*args: Any, **kwargs: Any) -> Any:
            with detached(), root(kwargs):
                return await fn(*args, **kwargs)

        return async_runner

    def runner(*args: Any, **kwargs: Any) -> Any:
        def _run() -> Any:
            with root(kwargs):
                return fn(*args, **kwargs)

        return contextvars.Context().run(_run)

    return runner
