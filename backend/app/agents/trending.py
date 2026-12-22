"""What developers are talking about this week, for trending suggestions.

One call to the Hacker News front page (Algolia) and, when Reddit keys are
set, one to r/programming. Results are kept for an hour, so a weekly run over
many users fetches them once. Failures are logged and return nothing: a
missing trend never stops the other suggestions (fail open).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

from app.config import get_settings
from app.observability import annotate, traced
from app.sources.base import source_headers

logger = logging.getLogger(__name__)

_HN_FRONT_PAGE = "https://hn.algolia.com/api/v1/search"
_REDDIT_HOT = "https://oauth.reddit.com/r/programming/hot"
_TIMEOUT_S = 10.0
_LIMIT = 50
CACHE_TTL_S = 3600.0

_cache: dict[str, object] = {"items": None, "at": 0.0}


@dataclass(frozen=True)
class TrendingItem:
    title: str
    url: str
    source: str  # "Hacker News" | "r/programming"
    points: int = 0


def clear_cache() -> None:
    _cache.update(items=None, at=0.0)


async def _hacker_news(client: httpx.AsyncClient) -> list[TrendingItem]:
    resp = await client.get(
        _HN_FRONT_PAGE, params={"tags": "front_page", "hitsPerPage": _LIMIT}
    )
    resp.raise_for_status()
    items: list[TrendingItem] = []
    for hit in resp.json().get("hits", []):
        title = str(hit.get("title") or "").strip()
        if not title:
            continue
        story_id = hit.get("objectID")
        url = str(hit.get("url") or "") or (
            f"https://news.ycombinator.com/item?id={story_id}" if story_id else ""
        )
        items.append(
            TrendingItem(
                title=title,
                url=url,
                source="Hacker News",
                points=int(hit.get("points") or 0),
            )
        )
    return items


async def _reddit(client: httpx.AsyncClient) -> list[TrendingItem]:
    settings = get_settings()
    if not (settings.reddit_client_id and settings.reddit_client_secret):
        return []
    from app.sources.reddit import _access_token

    token = await _access_token(client)
    resp = await client.get(
        _REDDIT_HOT,
        params={"limit": _LIMIT},
        headers={"Authorization": f"Bearer {token}"},
    )
    resp.raise_for_status()
    items: list[TrendingItem] = []
    for child in resp.json().get("data", {}).get("children", []):
        post = child.get("data") or {}
        title = str(post.get("title") or "").strip()
        if not title or post.get("stickied"):
            continue
        permalink = str(post.get("permalink") or "")
        items.append(
            TrendingItem(
                title=title,
                url=f"https://www.reddit.com{permalink}" if permalink else "",
                source="r/programming",
                points=int(post.get("score") or 0),
            )
        )
    return items


@traced("trending.fetch", inputs=(), output=False)
async def fetch_trending() -> list[TrendingItem]:
    """Front-page stories, cached for an hour; ``[]`` when off or unreachable."""
    if not get_settings().proactive_trending_enabled:
        return []
    cached = _cache["items"]
    if isinstance(cached, list) and time.time() - float(_cache["at"]) < CACHE_TTL_S:  # type: ignore[arg-type]
        annotate(cached=True, items=len(cached))
        return list(cached)
    items: list[TrendingItem] = []
    complete = True
    async with httpx.AsyncClient(
        timeout=_TIMEOUT_S, headers=source_headers()
    ) as client:
        for name, fetch in (("Hacker News", _hacker_news), ("Reddit", _reddit)):
            try:
                items.extend(await fetch(client))
            except Exception as exc:  # fail open
                complete = False
                annotate(**{f"{name.lower().replace(' ', '_')}_error": str(exc)[:200]})
                logger.warning("Trending topics from %s unavailable: %s", name, exc)
    # Cache only a full result, so the next run retries after a failure.
    if complete:
        _cache.update(items=items, at=time.time())
    annotate(cached=False, items=len(items))
    return list(items)
