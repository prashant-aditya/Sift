"""The tracing keys live in .env next to Sift's own settings.

Regression test: ``Settings`` used to reject unknown .env keys, so adding
``APP_ENV`` or ``TRACE_VIEWER_KEY`` (as .env.example suggests) stopped the API
from starting.
"""

from app.config import Settings


def test_settings_ignore_tracing_keys_in_env_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_PROVIDER=google\n"
        "APP_ENV=development\n"
        "TRACE_VIEWER_KEY=test-key\n"
        "TRACE_CAPTURE_LEVEL=summary\n"
        "LLM_PRICING_OVERRIDES={}\n",
        encoding="utf-8",
    )
    settings = Settings(_env_file=env_file)
    assert settings.llm_provider == "google"
    assert not hasattr(settings, "app_env")


def test_env_example_loads(tmp_path):
    """Every key in .env.example must be accepted."""
    from pathlib import Path

    example = Path(__file__).resolve().parents[2] / ".env.example"
    Settings(_env_file=example)
