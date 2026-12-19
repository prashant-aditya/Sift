from __future__ import annotations

import asyncio
import logging
from typing import Optional

import httpx

from app.sources.text import STOPWORDS, keywords
from app.sources.base import (
    SourceAdapter,
    SourceError,
    SourceResult,
    http_error_message,
    source_headers,
)

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
_ITEM_URL = "https://hn.algolia.com/api/v1/items"

# Algolia matches every query word by default, so a full sentence finds
# nothing; search the content words and make them optional.
_STOPWORDS = STOPWORDS  # kept for callers that import it from here


class HackerNewsAdapter(SourceAdapter):
    """Searches Hacker News stories via the Algolia API.

    Rate-limit policy: 2 req/sec, burst 10.
    Fetches top stories by relevance and comments for the first 5 stories.
    """

    name = "hackernews"
    display_name = "Hacker News"
    description = "Hacker News stories and top comments: practitioner discussion."
    max_results = 10
    timeout_seconds = 10

    _COMMENT_STORIES = 5

    def is_available(self) -> bool:
        return True

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> list[SourceResult]:
        limit = max_results or self.max_results
        terms = keywords(query) or [query.strip()]
        params: dict[str, str | int] = {
            "query": " ".join(terms),
            "tags": "story",
            "hitsPerPage": limit,
        }
        if len(terms) > 1:
            # Rank stories by how many keywords they match instead of
            # requiring all of them.
            params["optionalWords"] = " ".join(terms)
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, headers=source_headers()
            ) as client:
                resp = await client.get(_SEARCH_URL, params=params)
                resp.raise_for_status()
                hits = resp.json().get("hits", [])
                return await self._build_results(client, hits, limit)
        except httpx.TimeoutException as exc:
            logger.warning("HackerNews search timed out for query: %s", query)
            raise SourceError("timed out") from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("HackerNews search failed (%s): %s", exc, query)
            raise SourceError(http_error_message(exc)) from exc
        except httpx.HTTPError as exc:
            logger.warning("HackerNews unreachable: %s", exc)
            raise SourceError("unreachable") from exc

    async def _build_results(
        self,
        client: httpx.AsyncClient,
        hits: list[dict],
        limit: int,
    ) -> list[SourceResult]:
        selected = hits[:limit]

        # Fetch the top stories' comment threads concurrently.
        async def _no_comments() -> Optional[str]:
            return None

        comments = await asyncio.gather(
            *(
                self._fetch_top_comments(client, hit.get("objectID", ""))
                if idx < self._COMMENT_STORIES and hit.get("num_comments", 0) > 0
                else _no_comments()
                for idx, hit in enumerate(selected)
            )
        )

        results: list[SourceResult] = []
        for hit, raw_content in zip(selected, comments):
            story_id = hit.get("objectID", "")
            title = hit.get("title", "")
            url = hit.get("url") or f"https://news.ycombinator.com/item?id={story_id}"
            points = hit.get("points", 0)
            num_comments = hit.get("num_comments", 0)

            results.append(
                SourceResult(
                    title=title,
                    url=url,
                    snippet=f"{points} points | {num_comments} comments",
                    raw_content=raw_content,
                    source_name=self.name,
                    metadata={
                        "points": points,
                        "num_comments": num_comments,
                        "story_id": story_id,
                    },
                )
            )
        return results

    async def _fetch_top_comments(
        self, client: httpx.AsyncClient, story_id: str
    ) -> Optional[str]:
        try:
            resp = await client.get(f"{_ITEM_URL}/{story_id}")
            if resp.status_code != 200:
                return None
            children = resp.json().get("children", [])
            comments_with_text = [c for c in children if c.get("text")]
            comments_with_text.sort(key=lambda c: c.get("points") or 0, reverse=True)
            texts = [c["text"] for c in comments_with_text[:5]]
            return "\n---\n".join(texts) if texts else None
        except Exception:
            return None
