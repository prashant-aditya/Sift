from __future__ import annotations

import logging
from typing import Optional
from urllib.parse import quote

import httpx

from app.sources.text import search_phrase
from app.sources.base import (
    SourceAdapter,
    SourceError,
    SourceResult,
    http_error_message,
    source_headers,
)

logger = logging.getLogger(__name__)

_SEARCH_API = "https://en.wikipedia.org/w/api.php"
_SUMMARY_API = "https://en.wikipedia.org/api/rest_v1/page/summary"


class WikipediaAdapter(SourceAdapter):
    """Fetches article summaries via the Wikipedia REST + search APIs.

    Rate-limit policy: 5 req/sec, burst 20.
    Default max_results: 3 (top 3 article summaries).
    """

    name = "wikipedia"
    display_name = "Wikipedia"
    description = "Encyclopedia article summaries for definitions and background."
    max_results = 3
    timeout_seconds = 10

    def is_available(self) -> bool:
        return True

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> list[SourceResult]:
        limit = max_results or self.max_results
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, headers=source_headers()
            ) as client:
                # CirrusSearch needs every word to match: search key terms.
                titles = await self._search_titles(
                    client, search_phrase(query, 4), limit
                )
                return await self._fetch_summaries(client, titles)
        except httpx.TimeoutException as exc:
            logger.warning("Wikipedia search timed out for query: %s", query)
            raise SourceError("timed out") from exc
        except httpx.HTTPStatusError as exc:
            logger.warning("Wikipedia search failed (%s): %s", exc, query)
            raise SourceError(http_error_message(exc)) from exc
        except httpx.HTTPError as exc:
            logger.warning("Wikipedia unreachable: %s", exc)
            raise SourceError("unreachable") from exc

    async def _search_titles(
        self, client: httpx.AsyncClient, query: str, limit: int
    ) -> list[str]:
        resp = await client.get(
            _SEARCH_API,
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "srlimit": limit,
                "format": "json",
            },
        )
        resp.raise_for_status()
        hits = resp.json().get("query", {}).get("search", [])
        return [h["title"] for h in hits]

    async def _fetch_summaries(
        self, client: httpx.AsyncClient, titles: list[str]
    ) -> list[SourceResult]:
        results: list[SourceResult] = []
        for title in titles:
            resp = await client.get(f"{_SUMMARY_API}/{quote(title, safe='')}")
            if resp.status_code != 200:
                continue
            data = resp.json()
            page_url = (
                data.get("content_urls", {})
                .get("desktop", {})
                .get("page", f"https://en.wikipedia.org/wiki/{title}")
            )
            results.append(
                SourceResult(
                    title=data.get("title", title),
                    url=page_url,
                    snippet=data.get("description", ""),
                    raw_content=data.get("extract"),
                    source_name=self.name,
                )
            )
        return results
