"""FastAPI (ASGI) adapters: per-call ids and the request root span.

``CorrelationIdMiddleware`` (outermost, every environment)
    Reads ``X-Correlation-ID``, gives the call a ``trace_id`` and adds
    ``X-Trace-Id`` (and echoes ``X-Correlation-ID``) on **every** response.

``TraceRootMiddleware`` (dev only)
    Opens the root span ``"<METHOD> <route template>"``, buffers the JSON
    request body (≤ 200 KB), records the response (JSON ≤ 200 KB, or the SSE
    events with ``token`` events joined into ``answer``), closes the root after
    the **last** body chunk and saves the trace in an executor, so saving never
    adds latency. Non-SSE responses also carry ``X-LLM-Usage``.

Both are pure ASGI, so SSE responses stream through untouched.
"""

from __future__ import annotations

import asyncio
import codecs
import json
import logging
from typing import Any
from urllib.parse import parse_qs

from starlette.datastructures import Headers, MutableHeaders
from starlette.routing import Match

from app.observability import content_apis, request_ids, trace_config, tracing

logger = logging.getLogger("sift.trace")

MAX_BODY_BYTES = 200 * 1024
MAX_SSE_EVENTS = 200
MAX_USAGE_HEADER = 8_000

_pending: set[asyncio.Future] = set()


async def drain_pending() -> None:
    """Wait for trace saves still running in the executor (tests, shutdown)."""
    while _pending:
        await asyncio.gather(*list(_pending), return_exceptions=True)


class CorrelationIdMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        ids = request_ids.begin(Headers(scope=scope).get("x-correlation-id"))

        async def send_with_ids(message: dict) -> None:
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Trace-Id"] = ids.trace_id
                if ids.caller_id:
                    headers["X-Correlation-ID"] = ids.caller_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_ids)
        finally:
            request_ids.end(ids)


def match_route(scope: dict) -> tuple[str | None, dict[str, Any]]:
    """The matching route's template and its path parameters."""
    app = scope.get("app")
    routes = getattr(getattr(app, "router", None), "routes", None) or []
    for route in routes:
        try:
            match, child_scope = route.matches(scope)
        except Exception:
            continue
        if match == Match.FULL:
            return getattr(route, "path", None), child_scope.get("path_params") or {}
    return None, {}


def route_template(scope: dict) -> str | None:
    return match_route(scope)[0]


class _RootState:
    def __init__(self, trace: tracing.Trace) -> None:
        self.trace = trace
        self.closed = False
        self.error: BaseException | None = None
        self.status: int | None = None
        self.media_type = ""
        self.is_sse = False
        self.request_body = bytearray()
        self.request_bytes = 0
        self.request_type = ""
        self.body = bytearray()
        self.body_bytes = 0
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.sse_buffer = ""
        self.events: list[dict[str, Any]] = []
        self.event_count = 0
        self.answer: list[str] = []
        self.token_events = 0

    # -- request -----------------------------------------------------------

    def on_request_chunk(self, chunk: bytes) -> None:
        self.request_bytes += len(chunk)
        if len(self.request_body) < MAX_BODY_BYTES:
            self.request_body.extend(chunk[: MAX_BODY_BYTES - len(self.request_body)])

    def request_value(self) -> Any:
        if not self.request_bytes:
            return None
        if self.request_bytes > MAX_BODY_BYTES:
            return f"<{self.request_bytes} bytes {self.request_type or 'body'}; over the 200 KB capture limit>"
        if "json" in self.request_type:
            try:
                return json.loads(bytes(self.request_body))
            except ValueError:
                pass
        if self.request_type.startswith("multipart/"):
            return f"<{self.request_bytes} bytes multipart body>"
        return bytes(self.request_body).decode("utf-8", errors="replace")

    # -- response ----------------------------------------------------------

    def on_start(self, message: dict) -> None:
        self.status = int(message.get("status") or 0)
        headers = Headers(raw=message.get("headers") or [])
        self.media_type = headers.get("content-type", "")
        self.is_sse = self.media_type.startswith("text/event-stream")
        if not self.is_sse:
            usage = self.trace.llm_usage()
            if usage:
                value = json.dumps(usage, separators=(",", ":"), default=str)
                if len(value) <= MAX_USAGE_HEADER:
                    MutableHeaders(scope=message)["X-LLM-Usage"] = value

    def on_body(self, chunk: bytes) -> None:
        self.body_bytes += len(chunk)
        if self.is_sse:
            self.sse_buffer += self.decoder.decode(chunk)
            self._drain_sse()
        elif len(self.body) < MAX_BODY_BYTES:
            self.body.extend(chunk[: MAX_BODY_BYTES - len(self.body)])

    def _drain_sse(self, final: bool = False) -> None:
        text = self.sse_buffer.replace("\r\n", "\n")
        blocks = text.split("\n\n")
        self.sse_buffer = "" if final else blocks.pop()
        for block in blocks:
            self._on_sse_block(block)

    def _on_sse_block(self, block: str) -> None:
        name = "message"
        data: list[str] = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].lstrip())
        if not data:
            return
        raw = "\n".join(data)
        try:
            payload: Any = json.loads(raw)
        except ValueError:
            payload = raw
        self.event_count += 1
        if name == "token":
            self.token_events += 1
            content = payload.get("content") if isinstance(payload, dict) else payload
            if isinstance(content, str):
                self.answer.append(content)
            return
        if len(self.events) < MAX_SSE_EVENTS:
            self.events.append({"event": name, "data": payload})

    def response_value(self) -> Any:
        if self.is_sse:
            self._drain_sse(final=True)
            out: dict[str, Any] = {
                "events": self.events,
                "event_count": self.event_count,
            }
            if self.token_events:
                out["token_events"] = self.token_events
                out["answer"] = "".join(self.answer)
            return out
        if not self.body_bytes:
            return None
        if self.body_bytes > MAX_BODY_BYTES:
            return f"<{self.body_bytes} bytes {self.media_type}; over the 200 KB capture limit>"
        if "json" in self.media_type:
            try:
                return json.loads(bytes(self.body))
            except ValueError:
                pass
        if self.media_type.startswith("text/"):
            return bytes(self.body).decode("utf-8", errors="replace")
        return f"<{self.body_bytes} bytes {self.media_type or 'body'}>"


class TraceRootMiddleware:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not trace_config.tracing_enabled():
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path") or "")
        method = str(scope.get("method") or "GET").upper()
        if method == "OPTIONS" or content_apis.is_untraced_path(path):
            await self.app(scope, receive, send)
            return
        matched, path_params = match_route(scope)
        template = matched or path
        content_type, persist, registered = content_apis.route_info(method, template)
        if not content_apis.in_scope(persist, registered, trace_config.scope()):
            await self.app(scope, receive, send)
            return

        caller = request_ids.caller_id()
        attributes: dict[str, Any] = {
            "kind": "http",
            "api": template,
            "http_method": method,
        }
        if template != path:
            attributes["path"] = path
        if path_params.get("session_id"):
            attributes["session_id"] = str(path_params["session_id"])
        if caller:
            attributes["caller_trace_id"] = caller
        trace, owner = tracing.begin_trace(
            f"{method} {template}",
            content_type=content_type,
            persist=persist,
            attributes=attributes,
            correlation_id=caller,
            trace_id=request_ids.trace_id(),
        )
        if trace is None or not owner:
            await self.app(scope, receive, send)
            return

        state = _RootState(trace)
        state.request_type = Headers(scope=scope).get("content-type", "")
        query = (scope.get("query_string") or b"").decode("latin-1")
        if query:
            params = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(query).items()}
            tracing.SpanHandle(trace.root, trace).set_input(query=params)

        async def receive_and_record() -> dict:
            message = await receive()
            if message.get("type") == "http.request":
                try:
                    state.on_request_chunk(message.get("body") or b"")
                except Exception:  # pragma: no cover
                    logger.debug("tracing: request capture failed", exc_info=True)
            return message

        async def send_and_record(message: dict) -> None:
            try:
                kind = message.get("type")
                if kind == "http.response.start":
                    state.on_start(message)
                elif kind == "http.response.body":
                    state.on_body(message.get("body") or b"")
            except Exception:  # pragma: no cover
                logger.debug("tracing: response capture failed", exc_info=True)
            await send(message)
            if message.get("type") == "http.response.body" and not message.get(
                "more_body"
            ):
                self._close(state)

        try:
            await self.app(scope, receive_and_record, send_and_record)
        except BaseException as exc:
            state.error = exc
            raise
        finally:
            if not state.closed:
                self._close(state, incomplete=True)
            tracing.unbind(trace)

    @staticmethod
    def _close(state: _RootState, *, incomplete: bool = False) -> None:
        if state.closed:
            return
        state.closed = True
        trace = state.trace
        try:
            root = tracing.SpanHandle(trace.root, trace)
            body = state.request_value()
            if body is not None:
                root.set_input(body=body)
            status = state.status or (500 if state.error is not None else None)
            outputs: dict[str, Any] = {"status": status}
            response = state.response_value()
            if response is not None:
                outputs["response"] = response
            root.set_output(**outputs)
            if status is not None:
                trace.annotate(http_status=status)
            if incomplete and state.error is None:
                root.set_attr(response_incomplete=True)
            if (
                status is not None
                and status >= 500
                and trace.root.status == tracing.STATUS_OK
            ):
                trace.root.status = tracing.STATUS_ERROR
                trace.root.error = {"type": "HTTPError", "message": f"HTTP {status}"}
        except Exception:  # pragma: no cover
            logger.debug("tracing: root capture failed", exc_info=True)
        tracing.end_trace(trace, error=state.error, reset_context=False)
        _schedule_flush(trace)


def _schedule_flush(trace: tracing.Trace) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        tracing.flush(trace)
        return
    future = loop.run_in_executor(None, tracing.flush, trace)
    _pending.add(future)
    future.add_done_callback(_pending.discard)
