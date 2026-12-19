from __future__ import annotations

import httpx
import pytest
import respx

from app.sources import reddit
from app.sources.base import SourceError
from app.sources.reddit import RedditAdapter, _REDDIT_SEARCH, _TOKEN_URL


@pytest.fixture(autouse=True)
def _reset_token(monkeypatch: pytest.MonkeyPatch):
    """Each test starts without a cached OAuth token."""
    monkeypatch.setattr(
        reddit, "_token", {"value": None, "expires_at": 0.0, "client": None}
    )


@pytest.fixture
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDDIT_CLIENT_ID", "client-id")
    monkeypatch.setenv("REDDIT_CLIENT_SECRET", "client-secret")


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch, credentials) -> RedditAdapter:
    monkeypatch.setattr("app.sources.reddit._REDDIT_MIN_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr("app.sources.reddit._reddit_last_request_at", 0.0)
    return RedditAdapter()


def _token_route(token: str = "tok-1", expires_in: int = 3600):
    return respx.post(_TOKEN_URL).mock(
        return_value=httpx.Response(
            200, json={"access_token": token, "expires_in": expires_in}
        )
    )


def _search_payload(children: list[dict]) -> dict:
    return {"data": {"children": [{"data": c} for c in children]}}


class TestRedditAvailability:
    def test_unavailable_without_credentials(self):
        adapter = RedditAdapter()
        assert adapter.is_available() is False
        assert "REDDIT_CLIENT_ID" in (adapter.unavailable_reason() or "")

    def test_available_with_credentials(self, credentials):
        adapter = RedditAdapter()
        assert adapter.is_available() is True
        assert adapter.unavailable_reason() is None

    async def test_search_without_credentials_raises(self):
        with pytest.raises(SourceError, match="not configured"):
            await RedditAdapter().search("x")


class TestRedditValidResponse:
    @respx.mock
    async def test_returns_source_results(self, adapter: RedditAdapter):
        _token_route()
        permalink = "/r/test/comments/abc123/post_title/"
        comments_url = f"https://oauth.reddit.com{permalink.rstrip('/')}"
        search = respx.get(_REDDIT_SEARCH).mock(
            return_value=httpx.Response(
                200,
                json=_search_payload(
                    [
                        {
                            "title": "Post title",
                            "permalink": permalink,
                            "subreddit": "test",
                            "score": 42,
                            "num_comments": 7,
                            "selftext": "Post body",
                        }
                    ]
                ),
            )
        )
        respx.get(comments_url).mock(
            return_value=httpx.Response(
                200,
                json=[
                    {"data": {"children": []}},
                    {
                        "data": {
                            "children": [
                                {
                                    "kind": "t1",
                                    "data": {"body": "Comment A", "score": 10},
                                },
                                {
                                    "kind": "t1",
                                    "data": {"body": "Comment B", "score": 5},
                                },
                                {
                                    "kind": "t1",
                                    "data": {"body": "Comment C", "score": 99},
                                },
                            ]
                        }
                    },
                ],
            )
        )

        results = await adapter.search("fastapi")

        assert len(results) == 1
        assert results[0].title == "Post title"
        assert results[0].url.startswith("https://www.reddit.com/r/test/comments/")
        assert results[0].source_name == "reddit"
        assert "Post body" in (results[0].raw_content or "")
        assert "Comment C" in (results[0].raw_content or "")
        assert results[0].metadata["subreddit"] == "test"
        # The OAuth token is sent as a bearer header.
        assert search.calls[0].request.headers["Authorization"] == "bearer tok-1"

    @respx.mock
    async def test_respects_max_results(self, adapter: RedditAdapter):
        _token_route()
        route = respx.get(_REDDIT_SEARCH).mock(
            return_value=httpx.Response(
                200,
                json=_search_payload(
                    [
                        {
                            "title": "A",
                            "permalink": "/r/a/comments/1/a/",
                            "subreddit": "a",
                            "score": 1,
                            "num_comments": 1,
                        },
                        {
                            "title": "B",
                            "permalink": "/r/b/comments/2/b/",
                            "subreddit": "b",
                            "score": 1,
                            "num_comments": 1,
                        },
                        {
                            "title": "C",
                            "permalink": "/r/c/comments/3/c/",
                            "subreddit": "c",
                            "score": 1,
                            "num_comments": 1,
                        },
                    ]
                ),
            )
        )
        respx.get(url__startswith="https://oauth.reddit.com/r/").mock(
            return_value=httpx.Response(404)
        )

        results = await adapter.search("x", max_results=2)
        assert len(results) == 2
        assert route.called

    @respx.mock
    async def test_token_is_cached_between_searches(self, adapter: RedditAdapter):
        token = _token_route()
        respx.get(_REDDIT_SEARCH).mock(
            return_value=httpx.Response(200, json=_search_payload([]))
        )
        await adapter.search("x")
        await adapter.search("y")
        assert token.call_count == 1


class TestRedditEmptyAndErrors:
    @respx.mock
    async def test_empty_children_returns_empty(self, adapter: RedditAdapter):
        _token_route()
        respx.get(_REDDIT_SEARCH).mock(
            return_value=httpx.Response(200, json=_search_payload([]))
        )
        assert await adapter.search("x") == []

    @respx.mock
    async def test_timeout_raises_source_error(self, adapter: RedditAdapter):
        _token_route()
        respx.get(_REDDIT_SEARCH).mock(side_effect=httpx.ReadTimeout("timed out"))
        with pytest.raises(SourceError, match="timed out"):
            await adapter.search("x")

    @respx.mock
    async def test_bad_credentials_raise_auth_error(self, adapter: RedditAdapter):
        respx.post(_TOKEN_URL).mock(return_value=httpx.Response(401))
        with pytest.raises(SourceError, match="authentication failed"):
            await adapter.search("x")

    @respx.mock
    async def test_blocked_search_raises(self, adapter: RedditAdapter):
        _token_route()
        respx.get(_REDDIT_SEARCH).mock(return_value=httpx.Response(403))
        with pytest.raises(SourceError, match=r"blocked \(HTTP 403\)"):
            await adapter.search("x")

    @respx.mock
    async def test_429_retries_then_succeeds(
        self, adapter: RedditAdapter, monkeypatch: pytest.MonkeyPatch
    ):
        _token_route()
        respx.get(_REDDIT_SEARCH).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "0"}),
                httpx.Response(200, json=_search_payload([])),
            ]
        )
        assert await adapter.search("x") == []
