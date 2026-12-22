"""Which web addresses may call the API from a browser."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.main import create_app


def _allowed(client: TestClient, origin: str) -> str | None:
    response = client.options(
        "/api/v1/research",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    return response.headers.get("access-control-allow-origin")


def test_only_the_local_app_by_default():
    assert Settings(_env_file=None).cors_origins == ["http://localhost:3000"]


def test_origins_are_cleaned_and_include_the_frontend_url():
    settings = Settings(
        _env_file=None,
        frontend_url="https://sift.example.org/",
        allowed_origins=" http://localhost:3000, https://sift.example.org ,",
    )
    assert settings.cors_origins == [
        "https://sift.example.org",
        "http://localhost:3000",
    ]


def test_the_api_answers_listed_addresses_only(monkeypatch):
    monkeypatch.setenv(
        "ALLOWED_ORIGINS", "http://localhost:3000,https://sift.example.org"
    )
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        assert (
            _allowed(client, "https://sift.example.org") == "https://sift.example.org"
        )
        assert _allowed(client, "http://localhost:3000") == "http://localhost:3000"
        assert _allowed(client, "https://elsewhere.example.org") is None
    finally:
        get_settings.cache_clear()
