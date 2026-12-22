"""Query decomposition engine using Google Gemini (GenAI) LLM.

Breaks complex research queries into 2-4 focused sub-queries that can be
independently searched across multiple sources.  Simple, already-focused
queries are returned as a single-element list.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

import httpx
from google import genai
from google.genai import types

from app.config import get_settings
from app.core.llm import (
    LLMClient,
    fallback_model,
    note_fallback,
    nvidia_options,
    start_limit,
)
from app.core.llm_timeouts import within
from app.core.prompts import DECOMPOSITION_SYSTEM_PROMPT
from app.observability import annotate, llm_call, traced

logger = logging.getLogger(__name__)

DEFAULT_TEMPERATURE = 0.1
MAX_SUB_QUERIES = 4


class QueryAnalyzer:
    """Decomposes user queries into focused sub-queries via the Gemini API.

    Parameters
    ----------
    api_key:
        Google API key. Falls back to ``Settings.google_api_key``.
    model:
        Chat model identifier.  Falls back to ``Settings.llm_model``.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        settings = get_settings()
        self._provider = (settings.llm_provider or "google").lower()
        self._api_key = api_key or (
            settings.nvidia_api_key
            if self._provider == "nvidia"
            else settings.google_api_key
        )
        self._model = model or settings.llm_model
        self._nvidia_base_url = settings.nvidia_base_url.rstrip("/")

        # Use the async client surface for FastAPI usage.
        self._client = (
            genai.Client(api_key=self._api_key) if self._provider != "nvidia" else None
        )
        self._fallback = fallback_model(provider=self._provider, model=self._model)

    @traced("decompose_query", inputs=("query",))
    async def decompose(self, query: str) -> list[str]:
        """Break *query* into a list of focused sub-queries.

        Returns a single-element list when the query is already simple.
        Falls back to splitting on newlines if the LLM response is not
        valid JSON.
        """
        query = query.strip()
        if not query:
            return []

        try:
            raw = await self._ask_with_fallback(query)
        except Exception as exc:  # noqa: BLE001 - any LLM failure is recoverable here
            # A slow or failing model shouldn't end the search: the question
            # as asked is still a good query for every source.
            logger.warning(
                "Query decomposition failed (%s: %s); searching the question as asked",
                type(exc).__name__,
                exc,
            )
            annotate(decompose_fallback=True)
            return [query]
        logger.debug("QueryAnalyzer raw response: %s", raw)

        sub_queries = self._parse_response(raw, original_query=query)
        annotate(sub_queries=len(sub_queries[:MAX_SUB_QUERIES]))
        return sub_queries[:MAX_SUB_QUERIES]

    async def _ask_with_fallback(self, query: str) -> str:
        """The main model's reply, or the fallback model's when that fails."""
        limit = get_settings().llm_decompose_timeout_s
        try:
            return await within(
                self._ask_llm(query),
                seconds=start_limit(limit, self._fallback),
                what="Query decomposition",
            )
        except Exception as exc:  # noqa: BLE001 - any model failure can fall back
            fb = self._fallback
            if fb is None:
                raise
            note_fallback("decompose", exc, fb)
            client = LLMClient(
                provider=fb.provider, api_key=fb.api_key, model=fb.model, fallback=False
            )
            return await within(
                client.generate_text(
                    system=DECOMPOSITION_SYSTEM_PROMPT,
                    prompt=query,
                    role="decompose",
                    temperature=DEFAULT_TEMPERATURE,
                    max_tokens=512,
                ),
                seconds=limit,
                what="Query decomposition (fallback model)",
            )

    async def _ask_llm(self, query: str) -> str:
        """Raw decomposition reply from the configured provider."""
        if self._provider == "nvidia":
            raw = await self._decompose_via_nvidia(query)
        else:
            with llm_call(
                provider="google",
                model=self._model,
                role="decompose",
                system=DECOMPOSITION_SYSTEM_PROMPT,
                prompt=query,
                temperature=DEFAULT_TEMPERATURE,
            ):
                response = await self._client.aio.models.generate_content(  # type: ignore[union-attr]
                    model=self._model,
                    contents=query,
                    config=types.GenerateContentConfig(
                        system_instruction=DECOMPOSITION_SYSTEM_PROMPT,
                        temperature=DEFAULT_TEMPERATURE,
                    ),
                )
            raw = (response.text or "").strip()
        return raw

    async def _decompose_via_nvidia(self, query: str) -> str:
        url = f"{self._nvidia_base_url}/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self._api_key}"}
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": DECOMPOSITION_SYSTEM_PROMPT},
                {"role": "user", "content": query},
            ],
            "temperature": DEFAULT_TEMPERATURE,
            "stream": False,
            **nvidia_options(),
        }

        with llm_call(
            provider="nvidia",
            model=self._model,
            role="decompose",
            messages=payload["messages"],
            temperature=DEFAULT_TEMPERATURE,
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

    @staticmethod
    def _parse_response(raw: str, *, original_query: str) -> list[str]:
        """Parse the LLM output into a list of query strings.

        Strategy:
        1. Try ``json.loads`` directly.
        2. Try extracting the first JSON array from the text (handles
           markdown fences or stray prose around the array).
        3. Fall back to splitting on newlines and stripping bullets /
           numbering prefixes.
        4. If nothing usable remains, return the original query.
        """
        parsed = _try_json_parse(raw)
        if parsed is not None:
            return parsed

        match = re.search(r"\[.*]", raw, re.DOTALL)
        if match:
            parsed = _try_json_parse(match.group(0))
            if parsed is not None:
                return parsed

        lines = [
            re.sub(r"^\s*[-*\d.)\]]+\s*", "", line).strip()
            for line in raw.splitlines()
            if line.strip()
        ]
        lines = [line for line in lines if line]
        if lines:
            return lines

        return [original_query]


def _try_json_parse(text: str) -> Optional[list[str]]:
    """Return a list of non-empty strings if *text* is a valid JSON array."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(data, list):
        return None

    result = [str(item).strip() for item in data if str(item).strip()]
    return result if result else None
