"""Trending topics for proactive suggestions: the Hacker News front page,
r/programming with Reddit keys, an hour's cache, and failing open."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.agents import trending
from app.agents.trending import TrendingItem, fetch_trending
from app.sources import reddit

HN = "https://hn.algolia.com/api/v1/search"
REDDIT_HOT = "https://oauth.reddit.com/r/programming/hot"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch):
    trending.clear_cache()
    monkeypatch.setattr(
        reddit, "_token", {"value": None, "expires_at": 0.0, "client": None}
    )
    yield
    trending.clear_cache()


def _hn(*hits: dict) -> httpx.Response:
    return httpx.Response(200, json={"hits": list(hits)})


@pytest.mark.asyncio
@respx.mock
async def test_reads_the_hacker_news_front_page():
    route = respx.get(HN).mock(
        return_value=_hn(
            {
                "objectID": "1",
                "title": "Rust 2.0",
                "url": "https://rust",
                "points": 300,
            },
            {"objectID": "2", "title": "Ask HN: tools?", "url": None, "points": None},
            {"objectID": "3", "title": "", "url": "https://empty"},
        )
    )
    items = await fetch_trending()
    assert items == [
        TrendingItem("Rust 2.0", "https://rust", "Hacker News", 300),
        TrendingItem(
            "Ask HN: tools?",
            "https://news.ycombinator.com/item?id=2",
            "Hacker News",
            0,
        ),
    ]
    assert route.calls.last.request.url.params["tags"] == "front_page"


@pytest.mark.asyncio
@respx.mock
async def test_results_are_kept_for_an_hour(monkeypatch: pytest.MonkeyPatch):
    route = respx.get(HN).mock(return_value=_hn({"objectID": "1", "title": "A"}))
    clock = [1_000.0]
    monkeypatch.setattr(trending.time, "time", lambda: clock[0])
    await fetch_trending()
    clock[0] += 3_000
    await fetch_trending()
    assert route.call_count == 1
    clock[0] += 700
    await fetch_trending()
    assert route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_a_failure_returns_nothing_and_is_not_cached():
    route = respx.get(HN).mock(
        side_effect=[httpx.Response(503), _hn({"objectID": "1", "title": "Back"})]
    )
    assert await fetch_trending() == []
    assert [i.title for i in await fetch_trending()] == ["Back"]
    assert route.call_count == 2


@pytest.mark.asyncio
@respx.mock
async def test_adds_r_programming_with_reddit_keys(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("REDDIT_CLIENT_ID", "client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "client-secret")
    respx.get(HN).mock(return_value=_hn())
    respx.post(reddit._TOKEN_URL).mock(
        return_value=httpx.Response(200, json={"access_token": "tok", "expires_in": 60})
    )
    hot = respx.get(REDDIT_HOT).mock(
        return_value=httpx.Response(
            200,
            json={
                "data": {
                    "children": [
                        {"data": {"title": "Weekly thread", "stickied": True}},
                        {
                            "data": {
                                "title": "Zig 1.0",
                                "permalink": "/r/programming/comments/z/zig/",
                                "score": 512,
                            }
                        },
                    ]
                }
            },
        )
    )
    assert await fetch_trending() == [
        TrendingItem(
            "Zig 1.0",
            "https://www.reddit.com/r/programming/comments/z/zig/",
            "r/programming",
            512,
        )
    ]
    assert hot.calls.last.request.headers["Authorization"] == "Bearer tok"


@pytest.mark.asyncio
@respx.mock
async def test_switched_off_makes_no_calls(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PROACTIVE_TRENDING_ENABLED", "false")
    route = respx.get(HN).mock(return_value=_hn())
    assert await fetch_trending() == []
    assert route.call_count == 0
