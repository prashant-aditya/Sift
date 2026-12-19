"""Stack Overflow plugin: the config does the request; this class shortens
the query to key terms, improves the snippet and drops closed questions
without answers."""

from __future__ import annotations

from typing import Any, Optional

from app.sources.base import SourceResult
from app.sources.plugin import SourcePlugin
from app.sources.text import search_phrase


class StackOverflowPlugin(SourcePlugin):
    def build_params(self, query: str, max_results: int) -> dict[str, Any]:
        # Stack Exchange search needs every word to match, so a full
        # question finds nothing; search its key terms instead.
        return super().build_params(search_phrase(query, 3), max_results)

    def parse_item(self, item: dict[str, Any]) -> Optional[SourceResult]:
        result = super().parse_item(item)
        if result is None:
            return None
        answers = int(item.get("answer_count") or 0)
        if answers == 0 and item.get("closed_date"):
            return None
        score = int(item.get("score") or 0)
        status = (
            "accepted answer"
            if item.get("accepted_answer_id")
            else (f"{answers} answer{'s' if answers != 1 else ''}")
        )
        tags = ", ".join(item.get("tags") or [])
        summary = f"Score {score} · {status}" + (f" · {tags}" if tags else "")
        body = result.raw_content or ""
        return result.model_copy(update={"snippet": f"{summary}. {body[:240]}".strip()})
