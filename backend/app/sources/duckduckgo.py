from __future__ import annotations

import asyncio
import logging
from typing import Optional

try:
    from ddgs import DDGS  # type: ignore
    from ddgs.exceptions import DDGSException  # type: ignore
except Exception:  # pragma: no cover
    # The dependency is optional in some environments (e.g. CI / minimal installs).
    # Tests patch `app.sources.duckduckgo.DDGS`, so we must define the symbol.
    DDGS = None  # type: ignore[assignment]

    class DDGSException(Exception):  # type: ignore[no-redef]
        pass


from app.sources.base import SourceAdapter, SourceError, SourceResult

logger = logging.getLogger(__name__)


class DuckDuckGoAdapter(SourceAdapter):
    """Web search through the ``ddgs`` metasearch library (no key required).

    ``ddgs`` tries DuckDuckGo and falls back to other engines when one
    refuses. It needs ``primp`` 0.15.x (see requirements.txt).

    Rate-limit policy: 1 req/sec, burst 5.
    Hard timeout: 10 s.
    """

    name = "duckduckgo"
    display_name = "DuckDuckGo Web Search"
    description = "General web search: documentation, blogs and articles."
    max_results = 10
    timeout_seconds = 10

    _RATE_LIMIT_DELAY = 1.0

    def is_available(self) -> bool:
        return DDGS is not None

    def unavailable_reason(self) -> Optional[str]:
        return None if DDGS is not None else "the ddgs package is not installed"

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> list[SourceResult]:
        limit = max_results or self.max_results
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._sync_search, query, limit),
                timeout=self.timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            logger.warning("DuckDuckGo search timed out for query: %s", query)
            raise SourceError("timed out") from exc
        except SourceError:
            raise
        except Exception as exc:
            logger.warning("DuckDuckGo search failed for query %r: %s", query, exc)
            raise SourceError("search failed") from exc

    def _sync_search(self, query: str, max_results: int) -> list[SourceResult]:
        if DDGS is None:
            raise SourceError("the ddgs package is not installed")

        try:
            raw = DDGS().text(query, max_results=max_results)
        except DDGSException as exc:
            # ddgs raises when every engine came back empty.
            if "no results" in str(exc).lower():
                return []
            raise

        results: list[SourceResult] = []
        for item in raw or []:
            url = item.get("href", "")
            if not url.startswith(("http://", "https://")):
                continue
            results.append(
                SourceResult(
                    title=item.get("title", ""),
                    url=url,
                    snippet=item.get("body", ""),
                    raw_content=item.get("body"),
                    source_name=self.name,
                )
            )

        return results
