from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest
import respx

from app.resilience.rate_limiter import DEFAULT_SOURCE_LIMITS, RateLimitConfig
from app.sources.plugin import SourcePlugin
from app.sources.plugin_loader import (
    build_source_registry,
    discover_plugins,
    plugins_dir,
    source_rate_limits,
)

SHIPPED_PLUGINS = Path(__file__).resolve().parents[2] / "plugins"

_CONFIG = """
name: {name}
display_name: {display}
description: Test plugin
base_url: https://api.example.test
rate_limit:
  requests_per_second: 3
  burst: 4
search:
  path: /search
  params:
    q: "{{query}}"
  results_path: items
"""


def _plugin(root: Path, folder: str, *, name: str | None = None, code: str = ""):
    d = root / folder
    d.mkdir(parents=True)
    (d / "config.yaml").write_text(
        _CONFIG.format(name=name or folder, display=folder.title()), encoding="utf-8"
    )
    if code:
        (d / "__init__.py").write_text(code, encoding="utf-8")
    return d


class TestDiscovery:
    def test_config_only_and_custom_class_plugins(self, tmp_path: Path):
        _plugin(tmp_path, "plain")
        _plugin(
            tmp_path,
            "custom",
            code=(
                "from app.sources.plugin import SourcePlugin\n"
                "class CustomPlugin(SourcePlugin):\n"
                "    marker = 'custom'\n"
            ),
        )

        loaded, skipped = discover_plugins(tmp_path)

        by_name = {p.name: p for p in loaded}
        assert set(by_name) == {"plain", "custom"}
        assert type(by_name["plain"]) is SourcePlugin
        assert type(by_name["custom"]).__name__ == "CustomPlugin"
        assert by_name["custom"].plugin_dir == tmp_path / "custom"
        assert skipped == []

    def test_broken_plugins_are_skipped_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        _plugin(tmp_path, "good")
        bad_yaml = tmp_path / "bad_yaml"
        bad_yaml.mkdir()
        (bad_yaml / "config.yaml").write_text("name: [", encoding="utf-8")
        _plugin(tmp_path, "bad_import", code="import module_that_does_not_exist\n")
        _plugin(
            tmp_path,
            "two_classes",
            code=(
                "from app.sources.plugin import SourcePlugin\n"
                "class A(SourcePlugin): pass\n"
                "class B(SourcePlugin): pass\n"
            ),
        )
        _plugin(tmp_path, "clash", name="wikipedia")
        _plugin(tmp_path, "dupe_one", name="same")
        _plugin(tmp_path, "dupe_two", name="same")

        with caplog.at_level(logging.WARNING):
            loaded, skipped = discover_plugins(tmp_path, reserved={"wikipedia"})

        assert sorted(p.name for p in loaded) == ["good", "same"]
        reasons = {s.folder: s.reason for s in skipped}
        assert set(reasons) == {
            "bad_yaml",
            "bad_import",
            "two_classes",
            "clash",
            "dupe_two",
        }
        assert "unreadable" in reasons["bad_yaml"]
        assert "ModuleNotFoundError" in reasons["bad_import"]
        assert "more than one" in reasons["two_classes"]
        assert "'wikipedia' is taken" in reasons["clash"]
        assert "Skipping source plugin 'bad_import'" in caplog.text

    def test_ignores_hidden_private_and_configless_folders(self, tmp_path: Path):
        _plugin(tmp_path, "_template")
        _plugin(tmp_path, ".hidden")
        (tmp_path / "notes").mkdir()
        (tmp_path / "README.md").write_text("x", encoding="utf-8")

        loaded, skipped = discover_plugins(tmp_path)
        assert loaded == [] and skipped == []

    def test_missing_directory_is_empty(self, tmp_path: Path):
        assert discover_plugins(tmp_path / "missing") == ([], [])

    def test_plugins_dir_setting(self, tmp_path: Path, monkeypatch):
        assert plugins_dir() == SHIPPED_PLUGINS
        monkeypatch.setenv("PLUGINS_DIR", str(tmp_path))
        from app.config import get_settings

        get_settings.cache_clear()
        assert plugins_dir() == tmp_path


class TestRegistry:
    def test_builtins_plus_plugins_and_rate_limits(self, tmp_path: Path):
        _plugin(tmp_path, "extra")

        registry = build_source_registry(tmp_path)

        names = [a.name for a in registry.get_all()]
        assert names[:5] == ["duckduckgo", "wikipedia", "hackernews", "arxiv", "reddit"]
        assert names[5:] == ["extra"]

        limits = source_rate_limits(registry)
        assert limits["extra"] == RateLimitConfig(tokens_per_second=3.0, capacity=4.0)
        assert limits["wikipedia"] == DEFAULT_SOURCE_LIMITS["wikipedia"]

    def test_plugin_cannot_replace_a_builtin(self, tmp_path: Path):
        _plugin(tmp_path, "fake_wiki", name="wikipedia")
        registry = build_source_registry(tmp_path)
        assert type(registry.get("wikipedia")).__name__ == "WikipediaAdapter"


class TestShippedStackOverflowPlugin:
    def test_loads_from_the_plugins_folder(self):
        loaded, skipped = discover_plugins(SHIPPED_PLUGINS)
        so = next(p for p in loaded if p.name == "stackoverflow")
        assert type(so).__name__ == "StackOverflowPlugin"
        assert so.display_name == "Stack Overflow"
        assert so.is_available()  # the API key is optional
        assert skipped == []

    @respx.mock
    async def test_parses_stack_exchange_response(self, monkeypatch):
        monkeypatch.setenv("SO_API_KEY", "so-key")
        so = next(
            p for p in discover_plugins(SHIPPED_PLUGINS)[0] if p.name == "stackoverflow"
        )
        route = respx.get("https://api.stackexchange.com/2.3/search/advanced").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "title": "What is MVCC &amp; who supports it?",
                            "link": "https://stackoverflow.com/questions/27499",
                            "body": "<p>Recently Jeff posted about <b>deadlocks</b>.</p>",
                            "score": 49,
                            "answer_count": 15,
                            "accepted_answer_id": 1,
                            "is_answered": True,
                            "creation_date": 1219734261,
                            "tags": ["database", "mvcc"],
                        },
                        {
                            "title": "Closed and unanswered",
                            "link": "https://stackoverflow.com/questions/2",
                            "body": "<p>?</p>",
                            "score": -3,
                            "answer_count": 0,
                            "closed_date": 1219734261,
                            "creation_date": 1219734261,
                            "tags": [],
                        },
                    ]
                },
            )
        )

        results = await so.search("mvcc", max_results=5)

        params = route.calls[0].request.url.params
        assert params["q"] == "mvcc"
        assert params["site"] == "stackoverflow"
        assert params["pagesize"] == "5"
        assert params["key"] == "so-key"
        assert len(results) == 1
        r = results[0]
        assert r.title == "What is MVCC & who supports it?"
        assert r.snippet.startswith("Score 49 · accepted answer · database, mvcc.")
        assert r.raw_content == "Recently Jeff posted about deadlocks."
        assert r.metadata["answer_count"] == 15
        assert r.source_name == "stackoverflow"


def test_stackoverflow_searches_key_terms_for_long_questions():
    so = next(
        p for p in discover_plugins(SHIPPED_PLUGINS)[0] if p.name == "stackoverflow"
    )
    long_params = so.build_params(
        "How does PostgreSQL MVCC create dead row versions during UPDATE?", 5
    )
    assert long_params["q"] == "postgresql mvcc update"
    assert so.build_params("kafka offsets", 5)["q"] == "kafka offsets"
