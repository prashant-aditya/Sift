"""One logical LLM call: ``llm_call``, ``LLMCall``, usage extraction and cost.

An ``llm_call`` span holds the prompt, the settings, the tokens, the cost and one
entry per network attempt. Traces-ui finds LLM calls by the span name
``llm_call``, so that name must not change.

Usage::

    with llm_call(provider="google", model=m, role="synthesis",
                  messages=msgs, temperature=0.3) as call:
        resp = await client.aio.models.generate_content(...)  # patched: an attempt
        call.record_result(parsed)

    # Raw HTTP: give the tokens yourself, or the call is recorded at $0.
    with llm_call(provider="nvidia", model=m, role="decompose", messages=msgs) as call:
        data = (await http.post(...)).json()
        call.record_response(data)          # OpenAI-shaped JSON
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from app.observability import pricing, trace_capture, tracing

logger = logging.getLogger("sift.trace")

LLM_SPAN_NAME = "llm_call"
_UNSET = object()
_EFFORT_KEYS = ("effort", "reasoning_effort", "thinking_level")

_current_llm: ContextVar[LLMCall | None] = ContextVar("sift_llm_call", default=None)


# ---------------------------------------------------------------------------
# Usage / text extraction (provider-neutral)
# ---------------------------------------------------------------------------


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0

    def any(self) -> bool:
        return bool(self.input_tokens or self.output_tokens)


def _get(obj: Any, *names: str) -> Any:
    if obj is None:
        return None
    for name in names:
        val = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        if val is not None:
            return val
    return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def extract_usage(resp: Any) -> Usage | None:
    """Normalise Gemini / OpenAI / Anthropic / LangChain usage shapes.

    ``input_tokens`` is the whole prompt incl. cache reads and writes;
    ``output_tokens`` includes reasoning ("thinking") tokens.
    """
    if resp is None:
        return None
    try:
        meta = _get(resp, "usage_metadata", "usageMetadata")
        if meta is not None and _get(meta, "input_tokens") is not None:
            # LangChain AIMessage.usage_metadata
            in_details = _get(meta, "input_token_details") or {}
            out_details = _get(meta, "output_token_details") or {}
            return Usage(
                input_tokens=_int(_get(meta, "input_tokens")),
                output_tokens=_int(_get(meta, "output_tokens")),
                cached_input_tokens=_int(_get(in_details, "cache_read")),
                cache_write_tokens=_int(_get(in_details, "cache_creation")),
                reasoning_tokens=_int(_get(out_details, "reasoning")),
            )
        if meta is not None:
            # google-genai GenerateContentResponseUsageMetadata (or REST JSON)
            prompt = _int(_get(meta, "prompt_token_count", "promptTokenCount"))
            tool = _int(
                _get(meta, "tool_use_prompt_token_count", "toolUsePromptTokenCount")
            )
            candidates = _int(
                _get(meta, "candidates_token_count", "candidatesTokenCount")
            )
            thoughts = _int(_get(meta, "thoughts_token_count", "thoughtsTokenCount"))
            cached = _int(
                _get(meta, "cached_content_token_count", "cachedContentTokenCount")
            )
            usage = Usage(
                input_tokens=prompt + tool,
                output_tokens=candidates + thoughts,
                cached_input_tokens=cached,
                reasoning_tokens=thoughts,
            )
            return usage if usage.any() else None

        usage_obj = _get(resp, "usage")
        if usage_obj is None:
            return None
        if _get(usage_obj, "prompt_tokens", "completion_tokens") is not None:
            # OpenAI chat completions (and OpenAI-compatible APIs: NVIDIA, Groq)
            prompt_details = _get(usage_obj, "prompt_tokens_details")
            completion_details = _get(usage_obj, "completion_tokens_details")
            return Usage(
                input_tokens=_int(_get(usage_obj, "prompt_tokens")),
                output_tokens=_int(_get(usage_obj, "completion_tokens")),
                cached_input_tokens=_int(_get(prompt_details, "cached_tokens")),
                reasoning_tokens=_int(_get(completion_details, "reasoning_tokens")),
            )
        if _get(usage_obj, "input_tokens") is not None:
            read = _int(_get(usage_obj, "cache_read_input_tokens"))
            write = _int(_get(usage_obj, "cache_creation_input_tokens"))
            base = _int(_get(usage_obj, "input_tokens"))
            details = _get(usage_obj, "input_tokens_details")
            out_details = _get(usage_obj, "output_tokens_details")
            if read or write:  # Anthropic: input_tokens excludes the cache
                return Usage(
                    input_tokens=base + read + write,
                    output_tokens=_int(_get(usage_obj, "output_tokens")),
                    cached_input_tokens=read,
                    cache_write_tokens=write,
                )
            return Usage(  # OpenAI Responses API: input_tokens includes cache
                input_tokens=base,
                output_tokens=_int(_get(usage_obj, "output_tokens")),
                cached_input_tokens=_int(_get(details, "cached_tokens")),
                reasoning_tokens=_int(_get(out_details, "reasoning_tokens")),
            )
    except Exception:
        logger.debug("tracing: usage extraction failed", exc_info=True)
    return None


def _parts_text(parts: Any) -> str | None:
    if not parts:
        return None
    texts = []
    for part in parts:
        if _get(part, "thought"):
            continue
        text = _get(part, "text")
        if isinstance(text, str):
            texts.append(text)
    return "".join(texts) if texts else None


def extract_text(resp: Any) -> str | None:
    """The model's answer text, without thinking parts."""
    if resp is None:
        return None
    try:
        if isinstance(resp, str):
            return resp
        candidates = _get(resp, "candidates")
        if candidates:
            return _parts_text(_get(_get(candidates[0], "content"), "parts"))
        choices = _get(resp, "choices")
        if choices:
            first = choices[0]
            message = _get(first, "message") or _get(first, "delta")
            content = _get(message, "content")
            return content if isinstance(content, str) else None
        content = _get(resp, "content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):  # Anthropic content blocks
            return _parts_text(content)
    except Exception:
        logger.debug("tracing: text extraction failed", exc_info=True)
    return None


def extract_finish_reason(resp: Any) -> str | None:
    try:
        candidates = _get(resp, "candidates")
        if candidates:
            reason = _get(candidates[0], "finish_reason", "finishReason")
        else:
            choices = _get(resp, "choices")
            reason = _get(choices[0], "finish_reason") if choices else None
            reason = reason or _get(resp, "stop_reason")
        if reason is None:
            return None
        return str(
            getattr(reason, "name", None) or getattr(reason, "value", None) or reason
        )
    except Exception:
        return None


def extract_model(resp: Any) -> str | None:
    try:
        model = _get(resp, "model_version", "modelVersion", "model")
        return str(model) if model else None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# LLMCall
# ---------------------------------------------------------------------------


class LLMCall:
    """Collects the attempts of one logical call and prices them at the end."""

    def __init__(
        self,
        *,
        trace: tracing.Trace,
        handle: Any,
        owner_span: tracing.Span | None,
        step: str,
        provider: str | None,
        model: str | None,
        role: str | None,
        params: dict[str, Any],
        detached: bool = False,
    ) -> None:
        self.trace = trace
        self.handle = handle
        self.owner_span = owner_span
        self.step = step
        self.provider = pricing.canonical_provider(provider, model)
        self.model = model
        self.role = role
        self.params = {
            k: v for k, v in params.items() if v is not None or k == "temperature"
        }
        self.detached = detached
        self.attempts: list[dict[str, Any]] = []
        self.result: Any = _UNSET
        self.raw_response: Any = _UNSET
        self.finalized = False
        self.t0 = time.perf_counter()

    def __bool__(self) -> bool:
        return True

    # -- attempts ----------------------------------------------------------

    def start_attempt(
        self,
        *,
        source: str = "sdk",
        params: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        att: dict[str, Any] = {"attempt": len(self.attempts) + 1, "source": source}
        if params:
            att["params"] = trace_capture.capture(params, level="full")
        if model:
            att["model"] = model
        att["_t0"] = time.perf_counter()
        self.attempts.append(att)
        return att

    def finish_attempt(
        self,
        att: dict[str, Any],
        *,
        response: Any = None,
        usage: Usage | None = None,
        text: str | None = None,
        finish_reason: str | None = None,
        model_reported: str | None = None,
        error: BaseException | None = None,
        validation_error: str | None = None,
        incomplete: bool = False,
    ) -> None:
        if att.get("_done"):
            return
        att["_done"] = True
        try:
            att["duration_ms"] = int(
                (time.perf_counter() - att.get("_t0", self.t0)) * 1000
            )
            if response is not None:
                usage = usage or extract_usage(response)
                text = text if text is not None else extract_text(response)
                finish_reason = finish_reason or extract_finish_reason(response)
                model_reported = model_reported or extract_model(response)
            u = usage or Usage()
            att.update(
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cached_input_tokens=u.cached_input_tokens,
                cache_write_tokens=u.cache_write_tokens,
                reasoning_tokens=u.reasoning_tokens,
            )
            if finish_reason:
                att["finish_reason"] = finish_reason
            if text is not None:
                att["raw_output"] = trace_capture.truncate_text(text)
            if model_reported:
                att["model"] = model_reported
            if error is not None:
                att["api_error"] = f"{type(error).__name__}: {error}"[:2000]
            if validation_error:
                att["validation_error"] = str(validation_error)[:2000]
            if usage is None and error is None:
                att["usage_unknown"] = True
            if incomplete:
                att["stream_incomplete"] = True
        except Exception:  # pragma: no cover
            logger.debug("tracing: finish_attempt failed", exc_info=True)

    def record_usage(
        self,
        input_tokens: int,
        output_tokens: int,
        *,
        cached_input_tokens: int = 0,
        cache_write_tokens: int = 0,
        reasoning_tokens: int = 0,
        raw_output: str | None = None,
        finish_reason: str | None = None,
        model: str | None = None,
    ) -> None:
        """Record an attempt from tokens the caller counted (raw HTTP calls)."""
        att = self._caller_attempt()
        self.finish_attempt(
            att,
            usage=Usage(
                input_tokens=_int(input_tokens),
                output_tokens=_int(output_tokens),
                cached_input_tokens=_int(cached_input_tokens),
                cache_write_tokens=_int(cache_write_tokens),
                reasoning_tokens=_int(reasoning_tokens),
            ),
            text=raw_output,
            finish_reason=finish_reason,
            model_reported=model,
        )

    def record_response(self, response: Any, *, text: str | None = None) -> None:
        """Record an attempt from a provider response (object or JSON dict)."""
        att = self._caller_attempt()
        self.finish_attempt(att, response=response, text=text)

    def record_error(self, error: BaseException) -> None:
        att = self._caller_attempt()
        self.finish_attempt(att, error=error)

    def record_result(self, result: Any) -> None:
        self.result = result

    def record_raw_response(self, raw: Any) -> None:
        self.raw_response = raw

    def _caller_attempt(self) -> dict[str, Any]:
        previous_end = None
        if self.attempts:
            last = self.attempts[-1]
            previous_end = last.get("_t0", self.t0) + last.get("duration_ms", 0) / 1000
        att = self.start_attempt(source="caller")
        att["_t0"] = previous_end or self.t0
        return att

    # -- closing -----------------------------------------------------------

    def finalize(self, error: BaseException | None = None) -> None:
        if self.finalized:
            return
        self.finalized = True
        try:
            self._finalize(error)
        except Exception:
            logger.warning("tracing: could not finalise llm_call", exc_info=True)

    def finish(self, error: BaseException | None = None) -> None:
        """Finalise a detached call and close its span."""
        self.finalize(error)
        if self.detached:
            tracing.close_span(self.handle, error)

    def _finalize(self, error: BaseException | None) -> None:
        for att in self.attempts:
            if not att.get("_done"):
                recorder = att.get("_recorder")
                if recorder is not None:
                    recorder.complete(None, incomplete=True)
                else:
                    self.finish_attempt(att, error=error, incomplete=error is None)
        if error is not None and not self.attempts:
            self.record_error(error)

        when = self.trace.started_dt
        totals = Usage()
        cost = 0.0
        priced = True
        rate_key = None
        elapsed = 0
        for att in self.attempts:
            totals.input_tokens += att.get("input_tokens", 0)
            totals.output_tokens += att.get("output_tokens", 0)
            totals.cached_input_tokens += att.get("cached_input_tokens", 0)
            totals.cache_write_tokens += att.get("cache_write_tokens", 0)
            totals.reasoning_tokens += att.get("reasoning_tokens", 0)
            elapsed += att.get("duration_ms", 0)
            price = pricing.cost_breakdown(
                self.provider,
                att.get("model") or self.model,
                input_tokens=att.get("input_tokens", 0),
                output_tokens=att.get("output_tokens", 0),
                cached_input_tokens=att.get("cached_input_tokens", 0),
                cache_write_tokens=att.get("cache_write_tokens", 0),
                when=when,
            )
            cost += price["cost_usd"]
            priced = priced and price["priced"]
            rate_key = price["rate_key"]
        if not self.attempts:
            elapsed = int((time.perf_counter() - self.t0) * 1000)
            price = pricing.cost_breakdown(self.provider, self.model, when=when)
            priced, rate_key = price["priced"], price["rate_key"]

        last = self.attempts[-1] if self.attempts else {}
        reported = last.get("model")
        model_reported = (
            reported
            if reported
            and pricing.normalize_model_id(reported)
            != pricing.normalize_model_id(self.model)
            else None
        )
        validation_failures = sum(1 for a in self.attempts if a.get("validation_error"))
        failed = error is not None or (
            bool(self.attempts) and all(a.get("api_error") for a in self.attempts)
        )

        attributes: dict[str, Any] = {
            "provider": self.provider,
            "model": self.model,
            "role": self.role,
            "temperature": self.params.get("temperature"),
        }
        for key, value in self.params.items():
            if key != "temperature" and (
                value is None or isinstance(value, (str, int, float, bool))
            ):
                attributes[key] = value
        attributes.update(
            llm_elapsed_ms=elapsed,
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            cached_input_tokens=totals.cached_input_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            reasoning_tokens=totals.reasoning_tokens,
            total_tokens=totals.input_tokens + totals.output_tokens,
            estimated_cost=round(cost, 8),
            priced=priced,
            model_reported=model_reported,
            attempts=len(self.attempts),
            validation_failures=validation_failures or None,
            finish_reason=last.get("finish_reason"),
        )
        self.handle.set_attr(**attributes)
        clean = [
            {k: v for k, v in a.items() if not k.startswith("_")} for a in self.attempts
        ]
        outputs: dict[str, Any] = {"attempts": clean}
        if self.result is not _UNSET:
            outputs["result"] = self.result
        if self.raw_response is not _UNSET:
            outputs["raw_response"] = self.raw_response
        self.handle.set_output(**outputs)

        effort = next(
            (self.params[k] for k in _EFFORT_KEYS if self.params.get(k) is not None),
            None,
        )
        self.trace.record_llm_usage(
            step=self.step,
            role=self.role,
            provider=self.provider,
            model=rate_key or self.model,
            temperature=self.params.get("temperature"),
            max_tokens=self.params.get("max_tokens"),
            effort=effort,
            input_tokens=totals.input_tokens,
            output_tokens=totals.output_tokens,
            cached_input_tokens=totals.cached_input_tokens,
            cache_write_tokens=totals.cache_write_tokens,
            reasoning_tokens=totals.reasoning_tokens,
            cost_usd=cost,
            duration_ms=elapsed,
            error=failed,
            priced=priced,
        )


class _NoopCall:
    """Yielded by ``llm_call`` when no trace is running."""

    attempts: list[dict[str, Any]] = []
    finalized = True

    def __bool__(self) -> bool:
        return False

    def start_attempt(self, **_: Any) -> dict[str, Any]:
        return {}

    def finish_attempt(self, *_: Any, **__: Any) -> None:
        return None

    def record_usage(self, *_: Any, **__: Any) -> None:
        return None

    def record_response(self, *_: Any, **__: Any) -> None:
        return None

    def record_error(self, *_: Any, **__: Any) -> None:
        return None

    def record_result(self, *_: Any, **__: Any) -> None:
        return None

    def record_raw_response(self, *_: Any, **__: Any) -> None:
        return None

    def finalize(self, *_: Any, **__: Any) -> None:
        return None

    def finish(self, *_: Any, **__: Any) -> None:
        return None


NOOP_CALL = _NoopCall()


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def build_messages(
    messages: Any = None, prompt: Any = None, system: Any = None
) -> list[dict[str, Any]] | None:
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    if messages:
        for m in messages:
            if isinstance(m, dict):
                out.append({"role": m.get("role", "user"), "content": m.get("content")})
            else:
                out.append(
                    {
                        "role": getattr(m, "role", None) or getattr(m, "type", "user"),
                        "content": getattr(m, "content", str(m)),
                    }
                )
    if prompt:
        out.append({"role": "user", "content": prompt})
    return out or None


def in_llm_call() -> bool:
    """True inside an ``llm_call`` block, at any depth."""
    call = _current_llm.get()
    return call is not None and not call.finalized


def owning_call() -> LLMCall | None:
    """The explicit ``llm_call`` that the current code runs *directly* in."""
    call = _current_llm.get()
    if call is None or call.finalized:
        return None
    return call if call.owner_span is tracing.current_span() else None


@contextmanager
def llm_call(
    *,
    provider: str | None,
    model: str | None,
    role: str | None,
    messages: Any = None,
    prompt: Any = None,
    system: Any = None,
    response_model: Any = None,
    **params: Any,
) -> Iterator[Any]:
    """Open an ``llm_call`` span for one logical LLM call.

    Put the SDK call **directly** in the block: a patched SDK call made there
    becomes an attempt of this call. A nested ``llm_call`` joins this one.
    """
    trace = tracing.current_trace()
    if trace is None or trace.finished:
        yield NOOP_CALL
        return
    joined = owning_call()
    if joined is not None:
        yield joined
        return
    parent = tracing.current_span()
    step = parent.name if parent is not None else trace.endpoint
    with tracing.span(LLM_SPAN_NAME) as handle:
        call = LLMCall(
            trace=trace,
            handle=handle,
            owner_span=handle.span if handle else parent,
            step=step,
            provider=provider,
            model=model,
            role=role,
            params=params,
        )
        inputs: dict[str, Any] = {"messages": build_messages(messages, prompt, system)}
        if response_model is not None:
            inputs["response_model"] = getattr(
                response_model, "__name__", str(response_model)
            )
        handle.set_input(**inputs)
        handle.set_attr(provider=call.provider, model=model, role=role)
        token = _current_llm.set(call)
        failure: BaseException | None = None
        try:
            yield call
        except BaseException as exc:
            failure = exc
            raise
        finally:
            tracing._safe_reset(_current_llm, token, None)
            call.finalize(failure)


def start_llm_call(
    *,
    provider: str | None,
    model: str | None,
    role: str | None,
    messages: Any = None,
    **params: Any,
) -> LLMCall | _NoopCall:
    """Open an ``llm_call`` that outlives the current block (a stream).

    Call ``call.finish(error)`` when done; trace end finishes it otherwise.
    """
    trace = tracing.current_trace()
    if trace is None or trace.finished:
        return NOOP_CALL
    parent = tracing.current_span()
    handle = tracing.open_span(LLM_SPAN_NAME)
    call = LLMCall(
        trace=trace,
        handle=handle,
        owner_span=None,
        step=parent.name if parent is not None else trace.endpoint,
        provider=provider,
        model=model,
        role=role,
        params=params,
        detached=True,
    )
    handle.set_input(messages=build_messages(messages))
    handle.set_attr(provider=call.provider, model=model, role=role)
    trace.add_finalizer(lambda: call.finish(None))
    return call


# ---------------------------------------------------------------------------
# Stream recorders
# ---------------------------------------------------------------------------


class _StreamState:
    def __init__(self, call: LLMCall, att: dict[str, Any], on_done: Any) -> None:
        self.call = call
        self.att = att
        self.on_done = on_done
        self.texts: list[str] = []
        self.usage: Usage | None = None
        self.finish_reason: str | None = None
        self.model: str | None = None
        self.done = False
        att["_recorder"] = self

    def observe(self, chunk: Any) -> None:
        try:
            usage = extract_usage(chunk)
            if usage is not None and usage.any():
                self.usage = usage
            text = extract_text(chunk)
            if text:
                self.texts.append(text)
            self.finish_reason = extract_finish_reason(chunk) or self.finish_reason
            self.model = extract_model(chunk) or self.model
        except Exception:  # pragma: no cover
            logger.debug("tracing: stream observe failed", exc_info=True)

    def complete(
        self, error: BaseException | None, *, incomplete: bool = False
    ) -> None:
        if self.done:
            return
        self.done = True
        self.call.finish_attempt(
            self.att,
            usage=self.usage,
            text="".join(self.texts),
            finish_reason=self.finish_reason,
            model_reported=self.model,
            error=error,
            incomplete=incomplete,
        )
        if self.on_done is not None:
            try:
                self.on_done(error)
            except Exception:  # pragma: no cover
                logger.debug("tracing: stream on_done failed", exc_info=True)


class AsyncStreamRecorder:
    """Wraps an async stream; records the attempt when it is consumed."""

    def __init__(
        self, inner: Any, call: LLMCall, att: dict[str, Any], on_done: Any = None
    ) -> None:
        self._inner = inner
        self._iter = inner.__aiter__()
        self._state = _StreamState(call, att, on_done)

    def __aiter__(self) -> AsyncStreamRecorder:
        return self

    async def __anext__(self) -> Any:
        try:
            chunk = await self._iter.__anext__()
        except StopAsyncIteration:
            self._state.complete(None)
            raise
        except BaseException as exc:
            self._state.complete(exc)
            raise
        self._state.observe(chunk)
        return chunk

    async def aclose(self) -> None:
        closer = getattr(self._inner, "aclose", None)
        try:
            if closer is not None:
                await closer()
        finally:
            self._state.complete(None, incomplete=True)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class StreamRecorder:
    """Wraps a sync stream; records the attempt when it is consumed."""

    def __init__(
        self, inner: Any, call: LLMCall, att: dict[str, Any], on_done: Any = None
    ) -> None:
        self._inner = inner
        self._iter = iter(inner)
        self._state = _StreamState(call, att, on_done)

    def __iter__(self) -> StreamRecorder:
        return self

    def __next__(self) -> Any:
        try:
            chunk = next(self._iter)
        except StopIteration:
            self._state.complete(None)
            raise
        except BaseException as exc:
            self._state.complete(exc)
            raise
        self._state.observe(chunk)
        return chunk

    def close(self) -> None:
        closer = getattr(self._inner, "close", None)
        try:
            if closer is not None:
                closer()
        finally:
            self._state.complete(None, incomplete=True)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
