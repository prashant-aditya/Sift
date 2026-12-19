"""Per-call ids: ``trace_id`` for every request or task, plus the caller's id.

These are set in every environment (tracing on or off), so log lines can always
be matched to a call. ``X-Correlation-ID`` comes in, ``X-Trace-Id`` goes out.
"""

from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar, Token
from dataclasses import dataclass

_CORRELATION_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
TRACE_ID_RE = re.compile(r"^[0-9a-fA-F]{4,32}$")

_trace_id: ContextVar[str | None] = ContextVar("sift_call_trace_id", default=None)
_caller_id: ContextVar[str | None] = ContextVar("sift_call_caller_id", default=None)


@dataclass
class CallIds:
    trace_id: str
    caller_id: str | None
    tokens: tuple[Token, Token]


def new_trace_id() -> str:
    return uuid.uuid4().hex


def valid_correlation_id(value: str | None) -> str | None:
    """Return ``value`` when it is a safe correlation id, else ``None``."""
    if not value:
        return None
    value = value.strip()
    return value if _CORRELATION_RE.match(value) else None


def valid_trace_id(value: str | None) -> bool:
    return bool(value) and bool(TRACE_ID_RE.match(value or ""))


def begin(caller_id: str | None = None, *, trace_id: str | None = None) -> CallIds:
    """Give the current call a fresh ``trace_id`` and remember its caller."""
    tid = trace_id or new_trace_id()
    caller = valid_correlation_id(caller_id)
    tokens = (_trace_id.set(tid), _caller_id.set(caller))
    return CallIds(trace_id=tid, caller_id=caller, tokens=tokens)


def end(ids: CallIds) -> None:
    for var, token in ((_trace_id, ids.tokens[0]), (_caller_id, ids.tokens[1])):
        try:
            var.reset(token)
        except (ValueError, RuntimeError):
            var.set(None)


def trace_id() -> str | None:
    return _trace_id.get()


def caller_id() -> str | None:
    return _caller_id.get()


def call_ids_label() -> str:
    """``[<trace_id>]`` or ``[<trace_id>][from <caller8>]``, ``-`` outside a call."""
    tid = _trace_id.get()
    if not tid:
        return "-"
    caller = _caller_id.get()
    return f"[{tid}][from {caller[:8]}]" if caller else f"[{tid}]"


_factory_installed = False


def install_log_record_factory() -> None:
    """Stamp ``trace_id`` and ``call_ids`` on every log record (idempotent)."""
    global _factory_installed
    if _factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):  # type: ignore[no-untyped-def]
        record = previous(*args, **kwargs)
        try:
            record.trace_id = _trace_id.get() or "-"
            record.call_ids = call_ids_label()
        except Exception:  # pragma: no cover - logging must never fail
            record.trace_id = "-"
            record.call_ids = "-"
        return record

    logging.setLogRecordFactory(factory)
    _factory_installed = True
