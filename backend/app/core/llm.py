"""Provider-neutral, non-streaming LLM calls for structured backend features.

Entity extraction, agent reasoning, evaluation and suggestion features need
one prompt in and text or a JSON object out. ``LLMClient`` hides the
google/nvidia split that ``QueryAnalyzer`` and ``Synthesizer`` implement
inline, and records every call with ``llm_call`` for tracing.

It also holds the fallback model: when a call to the main model fails (quota
or rate limit, server or network error, or no answer in time), every model
call in the backend retries once on ``Settings.llm_fallback_model``.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

import httpx
from google import genai
from google.genai import types

from app.config import get_settings
from app.core.llm_timeouts import within
from app.observability import annotate, llm_call

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL | re.IGNORECASE)


def close_truncated_json(text: str) -> Optional[str]:
    """Repair a JSON object cut off mid-reply (e.g. ``finish_reason=length``).

    Keeps everything up to the last complete value inside a container and
    closes the brackets still open, so a truncated list keeps its finished
    items.  Returns ``None`` when there is nothing to salvage.
    """
    start = text.find("{")
    if start < 0:
        return None
    stack: list[str] = []
    in_string = escaped = False
    last_cut: Optional[tuple[int, list[str]]] = None
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack:
                return None
            stack.pop()
            if not stack:
                return text[start : i + 1]
            last_cut = (i + 1, list(stack))
    if last_cut is None:
        return None
    cut, still_open = last_cut
    closing = "".join("}" if c == "{" else "]" for c in reversed(still_open))
    return text[start:cut] + closing


def parse_json_object(raw: str) -> Optional[dict[str, Any]]:
    """Return the JSON object in *raw*, or ``None`` when there is none.

    Accepts a bare object, one wrapped in markdown fences, the first
    ``{...}`` span inside surrounding prose, or a truncated object (its
    complete items are kept).
    """
    text = (raw or "").strip()
    if not text:
        return None

    candidates = [text]
    fenced = _FENCE_RE.match(text)
    if fenced:
        candidates.append(fenced.group(1))
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    repaired = close_truncated_json(text)
    if repaired:
        candidates.append(repaired)

    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(data, dict):
            return data
    return None


@dataclass(frozen=True)
class FallbackModel:
    """The model a call switches to when the main model fails."""

    provider: str
    model: str
    api_key: str


def fallback_model(*, provider: str, model: str) -> Optional[FallbackModel]:
    """The configured fallback for a main *provider*/*model*, or ``None``.

    ``None`` when the fallback is switched off, has no API key, or is the
    main model itself.
    """
    settings = get_settings()
    fb_provider = (settings.llm_fallback_provider or "").strip().lower()
    fb_model = (settings.llm_fallback_model or "").strip()
    if fb_provider != "nvidia" or not fb_model or not settings.nvidia_api_key:
        return None
    if (provider or "").lower() == fb_provider and model == fb_model:
        return None
    return FallbackModel(
        provider=fb_provider, model=fb_model, api_key=settings.nvidia_api_key
    )


def start_limit(seconds: float, fallback: Optional[FallbackModel]) -> float:
    """How long the main model gets: shorter when a fallback can take over."""
    if fallback is None:
        return seconds
    return min(seconds, get_settings().llm_fallback_after_s)


def note_fallback(role: str, exc: BaseException, fallback: FallbackModel) -> None:
    """Log and trace a switch to the fallback model."""
    logger.warning(
        "The %s call failed on the main model (%s: %s); using %s",
        role,
        type(exc).__name__,
        str(exc)[:200],
        fallback.model,
    )
    annotate(llm_fallback=fallback.model, llm_fallback_reason=type(exc).__name__)


def nvidia_options() -> dict[str, Any]:
    """Extra request fields for NVIDIA's endpoint.

    Reasoning models there think before answering unless told not to, which
    can use the whole ``max_tokens`` budget and leave the answer empty.
    """
    if not get_settings().nvidia_disable_thinking:
        return {}
    return {"chat_template_kwargs": {"thinking": False, "enable_thinking": False}}


class LLMClient:
    """One-shot text/JSON generation on the configured provider.

    Parameters fall back to ``Settings``: ``llm_provider`` picks Gemini
    ("google", the default) or NVIDIA's OpenAI-compatible endpoint. A call
    that fails on that model is retried once on the fallback model, unless
    *fallback* is false.
    """

    def __init__(
        self,
        *,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        fallback: bool = True,
    ) -> None:
        settings = get_settings()
        self._provider = (provider or settings.llm_provider or "google").lower()
        self._api_key = api_key or (
            settings.nvidia_api_key
            if self._provider == "nvidia"
            else settings.google_api_key
        )
        self._model = model or settings.llm_model
        self._nvidia_base_url = settings.nvidia_base_url.rstrip("/")
        self._client: Any = None  # genai.Client, created on first use
        self._fallback = (
            fallback_model(provider=self._provider, model=self._model)
            if fallback
            else None
        )
        self._fallback_client: Optional[LLMClient] = None

    @property
    def model(self) -> str:
        return self._model

    async def generate_text(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        json_mode: bool = False,
    ) -> str:
        """Return the model's reply to *prompt* under *system*.

        Errors on the main model are retried on the fallback model, when one
        is configured; the fallback's own errors raise.
        """
        try:
            return await self._generate_once(
                system=system,
                prompt=prompt,
                role=role,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )
        except Exception as exc:  # noqa: BLE001 - any model failure can fall back
            if self._fallback is None:
                raise
            note_fallback(role, exc, self._fallback)
            if self._fallback_client is None:
                fb = self._fallback
                self._fallback_client = LLMClient(
                    provider=fb.provider,
                    api_key=fb.api_key,
                    model=fb.model,
                    fallback=False,
                )
            return await self._fallback_client.generate_text(
                system=system,
                prompt=prompt,
                role=role,
                temperature=temperature,
                max_tokens=max_tokens,
                json_mode=json_mode,
            )

    async def _generate_once(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> str:
        if self._provider == "nvidia":
            return await self._generate_via_nvidia(
                system=system,
                prompt=prompt,
                role=role,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        if self._client is None:
            self._client = genai.Client(api_key=self._api_key)
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            max_output_tokens=max_tokens,
            response_mime_type="application/json" if json_mode else None,
        )
        with llm_call(
            provider="google",
            model=self._model,
            role=role,
            system=system,
            prompt=prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            response = await within(
                self._client.aio.models.generate_content(
                    model=self._model,
                    contents=prompt,
                    config=config,
                ),
                seconds=start_limit(
                    get_settings().llm_request_timeout_s, self._fallback
                ),
                what=f"The {role} call",
            )
        return (response.text or "").strip()

    async def generate_json(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float = 0.1,
        max_tokens: int = 2048,
    ) -> Optional[dict[str, Any]]:
        """Return the JSON object the model replies with, or ``None``.

        ``None`` means the reply was not a JSON object; API errors raise.
        """
        raw = await self.generate_text(
            system=system,
            prompt=prompt,
            role=role,
            temperature=temperature,
            max_tokens=max_tokens,
            json_mode=True,
        )
        return parse_json_object(raw)

    async def _generate_via_nvidia(
        self,
        *,
        system: str,
        prompt: str,
        role: str,
        temperature: float,
        max_tokens: int,
    ) -> str:
        url = f"{self._nvidia_base_url}/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            **nvidia_options(),
        }
        with llm_call(
            provider="nvidia",
            model=self._model,
            role=role,
            messages=payload["messages"],
            temperature=temperature,
            max_tokens=max_tokens,
        ) as call:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            call.record_response(data)
        return (
            ((data.get("choices") or [{}])[0].get("message") or {})
            .get("content", "")
            .strip()
        )
