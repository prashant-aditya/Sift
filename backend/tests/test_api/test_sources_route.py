from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.sources import router
from app.sources.base import SourceAdapter
from app.sources.plugin import PluginConfig, SourcePlugin
from app.sources.registry import SourceRegistry


class _Builtin(SourceAdapter):
    def __init__(self, name: str, available: bool, reason: str | None = None):
        self.name = name
        self.display_name = name.title()
        self.description = f"{name} description"
        self._available = available
        self._reason = reason

    async def search(self, query, max_results=None):
        return []

    def is_available(self) -> bool:
        return self._available

    def unavailable_reason(self):
        return self._reason


def _client(registry: SourceRegistry | None) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    if registry is not None:
        app.state.source_registry = registry
    return TestClient(app)


def test_lists_builtins_and_plugins_without_auth():
    registry = SourceRegistry()
    registry.register(
        SourcePlugin(
            PluginConfig(
                name="stackoverflow",
                display_name="Stack Overflow",
                description="Q&A",
                base_url="https://api.stackexchange.com/2.3",
                search={"path": "/search", "results_path": "items"},
            )
        )
    )
    registry.register(_Builtin("wikipedia", True))
    registry.register(_Builtin("reddit", False, "needs REDDIT_CLIENT_ID"))
    registry.register(_Builtin("mystery", False))

    res = _client(registry).get("/api/v1/sources")

    assert res.status_code == 200
    body = res.json()
    # Built-ins first, registration order kept within each kind.
    assert [s["name"] for s in body] == [
        "wikipedia",
        "reddit",
        "mystery",
        "stackoverflow",
    ]
    assert body[0] == {
        "name": "wikipedia",
        "display_name": "Wikipedia",
        "description": "wikipedia description",
        "kind": "builtin",
        "available": True,
        "unavailable_reason": None,
    }
    assert body[1]["available"] is False
    assert body[1]["unavailable_reason"] == "needs REDDIT_CLIENT_ID"
    assert body[2]["unavailable_reason"] == "not available"
    assert body[3]["kind"] == "plugin"
    assert body[3]["display_name"] == "Stack Overflow"


def test_empty_registry_returns_empty_list():
    assert _client(None).get("/api/v1/sources").json() == []
