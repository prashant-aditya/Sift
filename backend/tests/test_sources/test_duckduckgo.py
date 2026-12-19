from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.sources.base import SourceError
from app.sources.duckduckgo import DDGSException, DuckDuckGoAdapter


@pytest.fixture
def adapter() -> DuckDuckGoAdapter:
    return DuckDuckGoAdapter()


def _make_raw_results(n: int = 3) -> list[dict]:
    return [
        {
            "title": f"Result {i}",
            "href": f"https://example.com/{i}",
            "body": f"Snippet for result {i}",
        }
        for i in range(n)
    ]


class TestDuckDuckGoValidResponse:
    async def test_returns_source_results(self, adapter: DuckDuckGoAdapter):
        mock_ddgs = MagicMock()
        mock_ddgs.text.return_value = _make_raw_results(3)

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            results = await adapter.search("python fastapi")

        assert len(results) == 3
        assert results[0].title == "Result 0"
        assert results[0].url == "https://example.com/0"
        assert results[0].source_name == "duckduckgo"

    async def test_respects_max_results(self, adapter: DuckDuckGoAdapter):
        mock_ddgs = MagicMock()
        mock_ddgs.text.return_value = _make_raw_results(2)

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            results = await adapter.search("test", max_results=2)

        mock_ddgs.text.assert_called_once_with("test", max_results=2)
        assert len(results) == 2


class TestDuckDuckGoEmptyResults:
    async def test_empty_list_from_api(self, adapter: DuckDuckGoAdapter):
        mock_ddgs = MagicMock()
        mock_ddgs.text.return_value = []

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            results = await adapter.search("obscure query xyz123")

        assert results == []


class TestDuckDuckGoTimeout:
    async def test_timeout_raises_source_error(self, adapter: DuckDuckGoAdapter):
        adapter.timeout_seconds = 0.01

        def _slow_search(*_a, **_kw):
            import time

            time.sleep(5)
            return []

        mock_ddgs = MagicMock()
        mock_ddgs.text.side_effect = _slow_search

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            with pytest.raises(SourceError, match="timed out"):
                await adapter.search("timeout query")


class TestDuckDuckGoMalformedResponse:
    async def test_items_without_a_web_url_are_skipped(
        self, adapter: DuckDuckGoAdapter
    ):
        mock_ddgs = MagicMock()
        mock_ddgs.text.return_value = [
            {"unexpected": "data"},
            {"title": "Relative", "href": "/go/v1/abc", "body": "x"},
            {"title": "Real", "href": "https://example.com/a", "body": "y"},
        ]

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            results = await adapter.search("malformed")

        assert [r.url for r in results] == ["https://example.com/a"]

    async def test_exception_raises_source_error(self, adapter: DuckDuckGoAdapter):
        mock_ddgs = MagicMock()
        mock_ddgs.text.side_effect = RuntimeError("API broke")

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            with pytest.raises(SourceError, match="search failed"):
                await adapter.search("error query")

    async def test_no_results_exception_returns_empty(self, adapter: DuckDuckGoAdapter):
        mock_ddgs = MagicMock()
        mock_ddgs.text.side_effect = DDGSException("No results found.")

        with patch("app.sources.duckduckgo.DDGS", return_value=mock_ddgs):
            assert await adapter.search("nothing here") == []

    async def test_missing_package_is_unavailable(self, adapter: DuckDuckGoAdapter):
        with patch("app.sources.duckduckgo.DDGS", None):
            assert adapter.is_available() is False
            assert "ddgs" in (adapter.unavailable_reason() or "")
            with pytest.raises(SourceError):
                await adapter.search("x")


class TestDuckDuckGoAvailability:
    def test_is_always_available(self, adapter: DuckDuckGoAdapter):
        assert adapter.is_available() is True
