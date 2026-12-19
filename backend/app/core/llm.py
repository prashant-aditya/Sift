"""Provider-neutral, non-streaming LLM calls for structured backend features.

Entity extraction, agent reasoning, evaluation and suggestion features need
one prompt in and text or a JSON object out. ``LLMClient`` hides the
google/nvidia split that ``QueryAnalyzer`` and ``Synthesizer`` implement
inline, and records every call with ``llm_call`` for tracing.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import httpx
from google import genai
from google.genai import types

from app.config import get_settings
from app.core.llm_timeouts import within
from app.observability import llm_call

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


class LLMClient:
    """One-shot text/JSON generation on the configured provider.

    Parameters fall back to ``Settings``: ``llm_provider`` picks Gemini
    ("google", the default) or NVIDIA's OpenAI-compatible endpoint.
    """

    def __init__(
        self,
        *,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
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
        """Return the model's reply to *prompt* under *system*."""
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
                seconds=get_settings().llm_request_timeout_s,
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
