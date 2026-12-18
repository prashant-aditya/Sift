from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from google.genai import types

from app.observability import llm_autotrace, tracing

VIEWER_KEY = "test-viewer-key"


@pytest.fixture
def dev_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("TRACE_LOG_SPANS", "false")
    monkeypatch.setenv("TRACE_VIEWER_KEY", VIEWER_KEY)
    yield


@pytest.fixture(autouse=True)
def _restore_patches() -> Iterator[None]:
    yield
    llm_autotrace.uninstall()


@contextmanager
def running_trace(name: str = "POST /test", **kwargs: Any) -> Iterator[tracing.Trace]:
    trace, owner = tracing.begin_trace(name, **kwargs)
    assert trace is not None and owner
    try:
        yield trace
    finally:
        tracing.end_trace(trace)


def genai_response(
    text: str = "answer",
    *,
    prompt: int = 100,
    out: int = 20,
    thoughts: int = 0,
    cached: int = 0,
    model: str = "gemini-2.5-flash",
    finish: Any = types.FinishReason.STOP,
    usage: bool = True,
) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text=text)]),
                finish_reason=finish,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt,
            candidates_token_count=out,
            thoughts_token_count=thoughts or None,
            cached_content_token_count=cached or None,
            total_token_count=prompt + out + thoughts,
        )
        if usage
        else None,
        model_version=model,
    )


def find_spans(span: dict[str, Any], name: str) -> list[dict[str, Any]]:
    found = [span] if span.get("name") == name else []
    for child in span.get("children") or []:
        found.extend(find_spans(child, name))
    return found


def span_names(span: dict[str, Any]) -> list[str]:
    names = [span["name"]]
    for child in span.get("children") or []:
        names.extend(span_names(child))
    return names
