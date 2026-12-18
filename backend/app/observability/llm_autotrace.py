"""Patch LLM SDKs so every call made inside a trace is recorded.

``install()`` replaces methods on the SDK **classes** (once, idempotent, marked
with ``__sift_autotrace__``, reversible with ``uninstall()``):

=================  ==============================================================
google-genai       ``Models.generate_content`` / ``generate_content_stream`` and
                   the ``AsyncModels`` versions
stdlib             ``ThreadPoolExecutor.submit`` runs jobs in the submitter's
                   trace (this also covers ``loop.run_in_executor``)
=================  ==============================================================

Each patched call: with no trace running, call the original. Otherwise read
the request; if an explicit ``llm_call`` owns the current span, record it as
that call's attempt, else open an ``llm_call`` span with role
``google.<method>``. Streams are wrapped and finish when consumed (or at trace
end). Raw HTTP calls (the NVIDIA branch) are not patched: wrap them in
``llm_call`` and call ``record_response``.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from app.observability import llm_tracing, tracing

logger = logging.getLogger("sift.trace")

MARK = "__sift_autotrace__"
_originals: dict[tuple[type, str], Any] = {}


# ---------------------------------------------------------------------------
# google-genai request adapter
# ---------------------------------------------------------------------------


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)


def _part_text(part: Any) -> str:
    if isinstance(part, str):
        return part
    text = _get(part, "text")
    if isinstance(text, str):
        return text
    blob = _get(part, "inline_data")
    if blob is not None:
        data = _get(blob, "data") or b""
        return f"<inline_data {_get(blob, 'mime_type') or '?'} {len(data)} bytes>"
    file_data = _get(part, "file_data")
    if file_data is not None:
        return f"<file {_get(file_data, 'file_uri') or '?'}>"
    return f"<{type(part).__name__}>"


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = _get(content, "parts")
    if parts is not None:
        return "".join(_part_text(p) for p in parts)
    if isinstance(content, list):
        return "".join(_part_text(p) for p in content)
    return _part_text(content)


def contents_to_messages(contents: Any) -> list[dict[str, Any]]:
    if contents is None:
        return []
    if isinstance(contents, str):
        return [{"role": "user", "content": contents}]
    items = contents if isinstance(contents, list) else [contents]
    messages: list[dict[str, Any]] = []
    for item in items:
        role = _get(item, "role") if not isinstance(item, str) else None
        messages.append({"role": role or "user", "content": _content_text(item)})
    return messages


_CONFIG_PARAMS = (
    ("temperature", "temperature"),
    ("max_output_tokens", "max_tokens"),
    ("top_p", "top_p"),
    ("top_k", "top_k"),
    ("seed", "seed"),
    ("response_mime_type", "response_mime_type"),
)


def genai_request(kwargs: dict[str, Any]) -> dict[str, Any]:
    """Provider-neutral view of a ``generate_content`` call."""
    config = kwargs.get("config")
    messages: list[dict[str, Any]] = []
    system = _get(config, "system_instruction")
    if system:
        messages.append({"role": "system", "content": _content_text(system)})
    messages.extend(contents_to_messages(kwargs.get("contents")))
    params: dict[str, Any] = {}
    for src, dst in _CONFIG_PARAMS:
        value = _get(config, src)
        if value is not None:
            params[dst] = value
    thinking = _get(config, "thinking_config")
    budget = _get(thinking, "thinking_budget")
    if budget is not None:
        params["thinking_budget"] = budget
    level = _get(thinking, "thinking_level")
    if level is not None:
        params["effort"] = str(getattr(level, "value", level))
    schema = _get(config, "response_schema")
    if schema is not None:
        params["response_schema"] = getattr(schema, "__name__", type(schema).__name__)
    return {
        "provider": "google",
        "model": kwargs.get("model"),
        "messages": messages,
        "params": params,
    }


# ---------------------------------------------------------------------------
# Wrappers
# ---------------------------------------------------------------------------


@contextmanager
def _attempt(req: dict[str, Any], method: str):  # type: ignore[no-untyped-def]
    """Yield ``(call, attempt)``: the owning call's, or a new ``llm_call``'s."""
    owner = llm_tracing.owning_call()
    if owner is not None:
        att = owner.start_attempt(
            source="sdk", params=req["params"], model=req["model"]
        )
        try:
            yield owner, att
        except BaseException as exc:
            owner.finish_attempt(att, error=exc)
            raise
        return
    with llm_tracing.llm_call(
        provider=req["provider"],
        model=req["model"],
        role=f"{req['provider']}.{method}",
        messages=req["messages"],
        **req["params"],
    ) as call:
        att = call.start_attempt(source="sdk", params=req["params"], model=req["model"])
        try:
            yield call, att
        except BaseException as exc:
            call.finish_attempt(att, error=exc)
            raise


def _stream_call(req: dict[str, Any], method: str) -> tuple[Any, dict[str, Any], Any]:
    owner = llm_tracing.owning_call()
    if owner is not None:
        att = owner.start_attempt(
            source="sdk", params=req["params"], model=req["model"]
        )
        return owner, att, None
    call = llm_tracing.start_llm_call(
        provider=req["provider"],
        model=req["model"],
        role=f"{req['provider']}.{method}",
        messages=req["messages"],
        **req["params"],
    )
    att = call.start_attempt(source="sdk", params=req["params"], model=req["model"])
    return call, att, call.finish


def _request_or_none(kwargs: dict[str, Any]) -> dict[str, Any] | None:
    try:
        return genai_request(kwargs)
    except Exception:
        logger.debug("tracing: could not read genai request", exc_info=True)
        return None


def _wrap_sync(orig: Callable[..., Any], method: str) -> Callable[..., Any]:
    @functools.wraps(orig)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        req = _request_or_none(kwargs) if tracing.is_active() else None
        if req is None:
            return orig(self, *args, **kwargs)
        with _attempt(req, method) as (call, att):
            resp = orig(self, *args, **kwargs)
            call.finish_attempt(att, response=resp)
            return resp

    return wrapper


def _wrap_async(orig: Callable[..., Any], method: str) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        req = _request_or_none(kwargs) if tracing.is_active() else None
        if req is None:
            return await orig(self, *args, **kwargs)
        with _attempt(req, method) as (call, att):
            resp = await orig(self, *args, **kwargs)
            call.finish_attempt(att, response=resp)
            return resp

    return wrapper


def _wrap_sync_stream(orig: Callable[..., Any], method: str) -> Callable[..., Any]:
    @functools.wraps(orig)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        req = _request_or_none(kwargs) if tracing.is_active() else None
        if req is None:
            return orig(self, *args, **kwargs)
        call, att, on_done = _stream_call(req, method)
        try:
            stream = orig(self, *args, **kwargs)
        except BaseException as exc:
            call.finish_attempt(att, error=exc)
            if on_done is not None:
                on_done(exc)
            raise
        return llm_tracing.StreamRecorder(stream, call, att, on_done)

    return wrapper


def _wrap_async_stream(orig: Callable[..., Any], method: str) -> Callable[..., Any]:
    @functools.wraps(orig)
    async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        req = _request_or_none(kwargs) if tracing.is_active() else None
        if req is None:
            return await orig(self, *args, **kwargs)
        call, att, on_done = _stream_call(req, method)
        try:
            stream = await orig(self, *args, **kwargs)
        except BaseException as exc:
            call.finish_attempt(att, error=exc)
            if on_done is not None:
                on_done(exc)
            raise
        return llm_tracing.AsyncStreamRecorder(stream, call, att, on_done)

    return wrapper


def _submit_wrapper(orig: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(orig)
    def submit(self: Any, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        trace = tracing.current_trace()
        if trace is None or trace.finished:
            return orig(self, fn, *args, **kwargs)
        return orig(
            self, tracing.run_bound, trace, tracing.current_span(), fn, *args, **kwargs
        )

    return submit


# ---------------------------------------------------------------------------
# install / uninstall
# ---------------------------------------------------------------------------


def patch_method(
    cls: type, name: str, factory: Callable[[Any], Callable[..., Any]]
) -> bool:
    """Replace ``cls.name`` with ``factory(original)``; idempotent."""
    original = cls.__dict__.get(name)
    if original is None or getattr(original, MARK, False):
        return False
    wrapped = factory(original)
    setattr(wrapped, MARK, True)
    _originals[(cls, name)] = original
    setattr(cls, name, wrapped)
    return True


def _install_genai() -> list[str]:
    try:
        from google.genai import models
    except Exception:  # pragma: no cover - SDK not installed
        return []
    patched = []
    plan = (
        (models.Models, "generate_content", _wrap_sync),
        (models.Models, "generate_content_stream", _wrap_sync_stream),
        (models.AsyncModels, "generate_content", _wrap_async),
        (models.AsyncModels, "generate_content_stream", _wrap_async_stream),
    )
    for cls, name, wrap in plan:

        def factory(orig: Any, _wrap: Any = wrap, _name: str = name) -> Any:
            return _wrap(orig, _name)

        if patch_method(cls, name, factory):
            patched.append(f"{cls.__name__}.{name}")
    return patched


def _install_threadpool() -> list[str]:
    from concurrent.futures import ThreadPoolExecutor

    if patch_method(ThreadPoolExecutor, "submit", _submit_wrapper):
        return ["ThreadPoolExecutor.submit"]
    return []


def install() -> list[str]:
    """Patch the SDKs; returns what was patched this call."""
    patched: list[str] = []
    try:
        patched += _install_threadpool()
        patched += _install_genai()
    except Exception:
        logger.warning("tracing: autotrace install failed", exc_info=True)
    if patched:
        logger.info("tracing: autotrace installed for %s", ", ".join(patched))
    return patched


def uninstall() -> None:
    for (cls, name), original in list(_originals.items()):
        setattr(cls, name, original)
        del _originals[(cls, name)]


def is_installed() -> bool:
    return bool(_originals)
