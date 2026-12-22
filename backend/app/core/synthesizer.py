"""LLM synthesis engine for generating cited answers from retrieved chunks.

Accepts a list of :class:`RetrievedChunk` objects and the original user query,
then streams a structured, cited answer token-by-token via the Gemini API.
Citations use numeric IDs (``[1]``, ``[2]``, …) that map back to the
retrieved source chunks.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Optional

import httpx
from pydantic import BaseModel
from google import genai
from google.genai import types

from app.config import get_settings
from app.core.llm import fallback_model, note_fallback, nvidia_options, start_limit
from app.core.llm_timeouts import with_idle_timeout, within
from app.core.prompts import (
    NO_SOURCES_RESPONSE,
    SYNTHESIS_SOURCE_HEADER_TEMPLATE,
    SYNTHESIS_SYSTEM_PROMPT,
    SYNTHESIS_USER_MESSAGE_TEMPLATE,
)
from app.db.vector_store import RetrievedChunk
from app.observability import annotate, llm_call

logger = logging.getLogger(__name__)

DEFAULT_TEMPERATURE = 0.3
DEFAULT_MAX_TOKENS = 2048


class CitationMapping(BaseModel):
    """Maps a numeric citation ID to its source metadata."""

    citation_id: int
    source_url: str
    source_name: str
    source_title: str
    original_citation_id: str


class SynthesisResult(BaseModel):
    """Container for a completed (non-streaming) synthesis."""

    answer: str
    citations: list[CitationMapping]


class Synthesizer:
    """Generates cited, streaming answers from retrieved chunks via Gemini.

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
        self._client = (
            genai.Client(api_key=self._api_key) if self._provider != "nvidia" else None
        )
        self._fallback = fallback_model(provider=self._provider, model=self._model)

    async def synthesize(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        *,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        notes: str = "",
    ) -> AsyncIterator[str]:
        """Stream a cited answer token-by-token.

        *notes* (multi-agent research) are added after the sources: what
        each agent found, so the answer can attribute perspectives.

        Yields individual string tokens as they arrive from the LLM.
        If *chunks* is empty, yields a single message explaining the lack of
        information without calling the LLM.

        When the main model fails before its first token (an error, or no
        start within ``llm_fallback_after_s``), the answer is streamed from
        the fallback model instead. A failure after the answer has started
        raises: restarting would repeat text the reader already has.
        """
        if not chunks:
            annotate(no_sources=True)
            yield NO_SOURCES_RESPONSE
            return

        user_message = _build_user_message(query, chunks, notes=notes)

        started = False
        try:
            async for t in self._stream_main(
                user_message, temperature=temperature, max_tokens=max_tokens
            ):
                started = True
                yield t
        except Exception as exc:  # noqa: BLE001 - any model failure can fall back
            fb = self._fallback
            if started or fb is None:
                raise
            note_fallback("synthesis", exc, fb)
            async for t in self._synthesize_via_nvidia(
                user_message,
                temperature=temperature,
                max_tokens=max_tokens,
                model=fb.model,
                api_key=fb.api_key,
            ):
                yield t

    async def _stream_main(
        self,
        user_message: str,
        *,
        temperature: float,
        max_tokens: int,
    ) -> AsyncIterator[str]:
        """Stream the answer from the main model."""
        settings = get_settings()
        first_token_s = start_limit(settings.llm_first_token_timeout_s, self._fallback)
        if self._provider == "nvidia":
            async for t in self._synthesize_via_nvidia(
                user_message,
                temperature=temperature,
                max_tokens=max_tokens,
                first_token_s=first_token_s,
            ):
                yield t
        else:
            with llm_call(
                provider="google",
                model=self._model,
                role="synthesis",
                system=SYNTHESIS_SYSTEM_PROMPT,
                prompt=user_message,
                temperature=temperature,
                max_tokens=max_tokens,
            ):
                stream = await within(
                    self._client.aio.models.generate_content_stream(  # type: ignore[union-attr]
                        model=self._model,
                        contents=user_message,
                        config=types.GenerateContentConfig(
                            system_instruction=SYNTHESIS_SYSTEM_PROMPT,
                            temperature=temperature,
                            max_output_tokens=max_tokens,
                        ),
                    ),
                    seconds=first_token_s,
                    what="Starting the answer",
                )

                async for chunk in with_idle_timeout(
                    stream,
                    first_s=first_token_s,
                    idle_s=settings.llm_stream_idle_timeout_s,
                    what="The answer",
                ):
                    if chunk.text:
                        yield chunk.text

    async def _synthesize_via_nvidia(
        self,
        user_message: str,
        *,
        temperature: float,
        max_tokens: int,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        first_token_s: Optional[float] = None,
    ) -> AsyncIterator[str]:
        """Stream from NVIDIA's endpoint: the main model, or the fallback
        when *model* and *api_key* are given."""
        model = model or self._model
        url = f"{self._nvidia_base_url}/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key or self._api_key}"}
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": SYNTHESIS_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
            # Without this a streamed answer reports no token counts.
            "stream_options": {"include_usage": True},
            **nvidia_options(),
        }

        with llm_call(
            provider="nvidia",
            model=model,
            role="synthesis",
            messages=payload["messages"],
            temperature=temperature,
            max_tokens=max_tokens,
        ) as call:
            text: list[str] = []
            usage: dict | None = None
            finish_reason: str | None = None
            settings = get_settings()
            # The read timeout covers waiting for the first token and every
            # gap after it.
            timeout = httpx.Timeout(
                connect=15.0,
                read=first_token_s or settings.llm_first_token_timeout_s,
                write=30.0,
                pool=15.0,
            )
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with client.stream(
                    "POST", url, json=payload, headers=headers
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            continue
                        data_str = line[len("data:") :].strip()
                        if data_str == "[DONE]":
                            break
                        import json

                        try:
                            data = json.loads(data_str)
                        except Exception:
                            continue
                        usage = data.get("usage") or usage
                        choices = data.get("choices") or []
                        if not choices:
                            continue
                        finish_reason = choices[0].get("finish_reason") or finish_reason
                        delta = (choices[0].get("delta") or {}).get("content")
                        if delta:
                            text.append(delta)
                            yield delta
            call.record_response(
                {
                    "usage": usage,
                    "choices": [
                        {
                            "message": {"content": "".join(text)},
                            "finish_reason": finish_reason,
                        }
                    ],
                }
            )

    async def synthesize_complete(
        self,
        query: str,
        chunks: list[RetrievedChunk],
        *,
        temperature: float = DEFAULT_TEMPERATURE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> SynthesisResult:
        """Return the full answer and citation map (non-streaming convenience)."""
        tokens: list[str] = []
        async for token in self.synthesize(
            query,
            chunks,
            temperature=temperature,
            max_tokens=max_tokens,
        ):
            tokens.append(token)

        return SynthesisResult(
            answer="".join(tokens),
            citations=build_citation_map(chunks),
        )

    @staticmethod
    def build_citation_map(chunks: list[RetrievedChunk]) -> list[CitationMapping]:
        """Public accessor for the citation mapping."""
        return build_citation_map(chunks)


def build_citation_map(chunks: list[RetrievedChunk]) -> list[CitationMapping]:
    """Create the numeric-ID → source-metadata mapping for a chunk list."""
    return [
        CitationMapping(
            citation_id=idx + 1,
            source_url=rc.chunk.source_url,
            source_name=rc.chunk.source_name,
            source_title=rc.chunk.source_title,
            original_citation_id=rc.citation_id,
        )
        for idx, rc in enumerate(chunks)
    ]


def _build_user_message(
    query: str, chunks: list[RetrievedChunk], *, notes: str = ""
) -> str:
    """Format the user prompt with numbered source blocks."""
    source_blocks: list[str] = []
    for idx, rc in enumerate(chunks, start=1):
        header = SYNTHESIS_SOURCE_HEADER_TEMPLATE.format(
            idx=idx,
            source_name=rc.chunk.source_name,
            source_title=rc.chunk.source_title,
        )
        source_blocks.append(f"{header}\n{rc.chunk.text}")

    sources_text = "\n\n".join(source_blocks)
    if notes.strip():
        sources_text += "\n\n" + notes.strip()

    return SYNTHESIS_USER_MESSAGE_TEMPLATE.format(
        sources_text=sources_text, query=query
    )
