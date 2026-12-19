from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from app.resilience.rate_limiter import RateLimitConfig
from app.sources.base import SourceError
from app.sources.plugin import (
    PluginConfig,
    PluginConfigError,
    SourcePlugin,
    clean_text,
    dig,
    load_plugin_config,
    parse_published,
)

BASE = "https://api.example.test/v1"


def _config(**overrides) -> PluginConfig:
    data = {
        "name": "example",
        "display_name": "Example",
        "description": "An example API",
        "base_url": BASE,
        "search": {
            "path": "/search",
            "params": {"q": "{query}", "limit": "{max_results}", "lang": "en"},
            "results_path": "data.items",
            "fields": {
                "title": "name",
                "url": "links.html",
                "snippet": "summary",
                "content": "body",
                "published": "created",
                "metadata": {"votes": "stats.votes"},
            },
        },
    }
    data.update(overrides)
    return PluginConfig.model_validate(data)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


class TestPluginConfig:
    def test_loads_readme_example_schema(self, tmp_path: Path):
        path = _write(
            tmp_path,
            """
name: stackoverflow
display_name: Stack Overflow
description: Search Stack Overflow questions and answers
base_url: https://api.stackexchange.com/2.3/
rate_limit:
  requests_per_second: 1
  burst: 5
auth:
  type: api_key
  env_var: SO_API_KEY
""",
        )
        config = load_plugin_config(path)
        assert config.name == "stackoverflow"
        assert config.base_url == "https://api.stackexchange.com/2.3"
        assert config.rate_limit.burst == 5
        assert config.auth.type == "api_key"
        assert config.search is None

    @pytest.mark.parametrize(
        "body, message",
        [
            ("name: Bad Name\ndisplay_name: X\nbase_url: https://x.test", "name"),
            ("name: ok\ndisplay_name: X\nbase_url: ftp://x.test", "base_url"),
            ("name: ok\ndisplay_name: X", "base_url"),
            ("- just\n- a list", "mapping"),
            ("name: [unclosed", "unreadable"),
            (
                "name: ok\ndisplay_name: X\nbase_url: https://x.test\n"
                "auth:\n  type: magic",
                "auth.type",
            ),
        ],
    )
    def test_invalid_configs_explain_the_problem(
        self, tmp_path: Path, body: str, message: str
    ):
        with pytest.raises(PluginConfigError, match=message):
            load_plugin_config(_write(tmp_path, body))

    def test_missing_file(self, tmp_path: Path):
        with pytest.raises(PluginConfigError, match="not found"):
            load_plugin_config(tmp_path / "nope.yaml")


class TestHelpers:
    def test_dig_follows_dicts_and_list_indexes(self):
        data = {"a": {"b": [{"c": 1}, {"c": 2}]}}
        assert dig(data, "a.b.1.c") == 2
        assert dig(data, "a.x.c") is None
        assert dig(data, "a.b.9.c") is None
        assert dig(data, "") is data

    def test_clean_text_strips_tags_and_entities(self):
        assert (
            clean_text("<p>Use &quot;MVCC&quot;\n<b>now</b></p>", strip_html=True)
            == 'Use "MVCC" now'
        )
        assert clean_text("<b>keep</b>", strip_html=False) == "<b>keep</b>"
        assert clean_text(None, strip_html=True) == ""

    def test_parse_published(self):
        assert parse_published(0) == datetime(1970, 1, 1, tzinfo=timezone.utc)
        assert parse_published("2024-05-01T10:00:00Z") == datetime(
            2024, 5, 1, 10, tzinfo=timezone.utc
        )
        assert parse_published("2024-05-01").tzinfo is not None
        assert parse_published("yesterday") is None
        assert parse_published(None) is None


class TestAvailability:
    def test_config_only_plugin_with_search_is_available(self):
        plugin = SourcePlugin(_config())
        assert plugin.is_available()
        assert plugin.kind == "plugin"
        assert plugin.description == "An example API"

    def test_required_key_missing(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("EXAMPLE_KEY", raising=False)
        plugin = SourcePlugin(
            _config(auth={"type": "api_key", "env_var": "EXAMPLE_KEY", "param": "k"})
        )
        assert plugin.unavailable_reason() == "needs EXAMPLE_KEY"

    def test_optional_key_missing_is_fine(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.delenv("EXAMPLE_KEY", raising=False)
        plugin = SourcePlugin(
            _config(
                auth={
                    "type": "api_key",
                    "env_var": "EXAMPLE_KEY",
                    "param": "k",
                    "required": False,
                }
            )
        )
        assert plugin.is_available()

    def test_disabled_oauth_and_no_search(self):
        assert (
            SourcePlugin(_config(enabled=False)).unavailable_reason()
            == "disabled in config.yaml"
        )
        assert "auth_headers" in (
            SourcePlugin(_config(auth={"type": "oauth"})).unavailable_reason() or ""
        )
        assert "no search" in (
            SourcePlugin(_config(search=None)).unavailable_reason() or ""
        )

    def test_subclass_with_own_search_needs_no_search_section(self):
        class Custom(SourcePlugin):
            async def search(self, query, max_results=None):
                return []

        assert Custom(_config(search=None)).is_available()

    def test_rate_limit_maps_to_token_bucket(self):
        plugin = SourcePlugin(
            _config(rate_limit={"requests_per_second": 2, "burst": 7})
        )
        assert plugin.rate_limit() == RateLimitConfig(
            tokens_per_second=2.0, capacity=7.0
        )

    async def test_search_when_unavailable_raises(self):
        with pytest.raises(SourceError, match="disabled"):
            await SourcePlugin(_config(enabled=False)).search("q")


def _payload(n: int = 3) -> dict:
    return {
        "data": {
            "items": [
                {
                    "name": f"Item &amp; {i}",
                    "links": {"html": f"https://example.test/{i}"},
                    "summary": f"<p>Summary {i}</p>",
                    "body": f"<div>Body {i}</div>",
                    "created": 1700000000 + i,
                    "stats": {"votes": i},
                }
                for i in range(n)
            ]
            + [{"name": "no url", "links": {"html": "/relative"}}, "not-a-dict"]
        }
    }


class TestDeclarativeSearch:
    @respx.mock
    async def test_maps_fields_and_substitutes_params(self):
        route = respx.get(f"{BASE}/search").mock(
            return_value=httpx.Response(200, json=_payload(3))
        )
        results = await SourcePlugin(_config()).search("rust async", max_results=2)

        params = route.calls[0].request.url.params
        assert params["q"] == "rust async"
        assert params["limit"] == "2"
        assert params["lang"] == "en"
        assert len(results) == 2
        first = results[0]
        assert first.title == "Item & 0"
        assert first.url == "https://example.test/0"
        assert first.snippet == "Summary 0"
        assert first.raw_content == "Body 0"
        assert first.source_name == "example"
        assert first.published_date == datetime.fromtimestamp(
            1700000000, tz=timezone.utc
        )
        assert first.metadata == {"votes": 0}

    @respx.mock
    async def test_skips_items_without_web_urls(self):
        respx.get(f"{BASE}/search").mock(
            return_value=httpx.Response(200, json=_payload(1))
        )
        results = await SourcePlugin(_config()).search("q", max_results=10)
        assert [r.url for r in results] == ["https://example.test/0"]

    @respx.mock
    async def test_api_key_as_param_and_header(self, monkeypatch):
        monkeypatch.setenv("EXAMPLE_KEY", "secret-1")
        route = respx.get(f"{BASE}/search").mock(
            return_value=httpx.Response(200, json=_payload(0))
        )
        await SourcePlugin(
            _config(auth={"type": "api_key", "env_var": "EXAMPLE_KEY", "param": "key"})
        ).search("q")
        await SourcePlugin(
            _config(
                auth={"type": "api_key", "env_var": "EXAMPLE_KEY", "header": "X-Key"}
            )
        ).search("q")
        await SourcePlugin(
            _config(auth={"type": "bearer", "env_var": "EXAMPLE_KEY"})
        ).search("q")

        first, second, third = (c.request for c in route.calls)
        assert first.url.params["key"] == "secret-1"
        assert second.headers["X-Key"] == "secret-1"
        assert "key" not in second.url.params
        assert third.headers["Authorization"] == "Bearer secret-1"

    @respx.mock
    async def test_results_path_not_a_list_returns_empty(self):
        respx.get(f"{BASE}/search").mock(
            return_value=httpx.Response(200, json={"data": {"items": {"x": 1}}})
        )
        assert await SourcePlugin(_config()).search("q") == []

    @pytest.mark.parametrize(
        "response, message",
        [
            (httpx.Response(429), r"rate limited \(HTTP 429\)"),
            (httpx.Response(403), r"blocked \(HTTP 403\)"),
            (httpx.Response(200, text="<html>"), "not JSON"),
        ],
    )
    @respx.mock
    async def test_failures_raise_source_error(self, response, message):
        respx.get(f"{BASE}/search").mock(return_value=response)
        with pytest.raises(SourceError, match=message):
            await SourcePlugin(_config()).search("q")

    @respx.mock
    async def test_timeout_and_connection_errors(self):
        respx.get(f"{BASE}/search").mock(
            side_effect=[httpx.ReadTimeout("slow"), httpx.ConnectError("down")]
        )
        plugin = SourcePlugin(_config())
        with pytest.raises(SourceError, match="timed out"):
            await plugin.search("q")
        with pytest.raises(SourceError, match="unreachable"):
            await plugin.search("q")
