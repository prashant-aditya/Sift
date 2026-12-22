"""The tracing keys live in .env next to Sift's own settings.

Regression test: ``Settings`` used to reject unknown .env keys, so adding
``APP_ENV`` or ``TRACE_VIEWER_KEY`` (as .env.example suggests) stopped the API
from starting.
"""

from pathlib import Path

from app.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"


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


def test_env_example_loads():
    """Every key in .env.example must be accepted."""
    Settings(_env_file=ENV_EXAMPLE)


def test_env_example_is_safe_to_copy_to_a_server():
    """A plain copy must not record people's questions, open the trace viewer
    with a published key, or turn the fallback on with a key that can't work."""
    active = {
        line.split("=", 1)[0].strip()
        for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    assert "GOOGLE_API_KEY" in active
    assert not active & {"APP_ENV", "ENV", "TRACE_VIEWER_KEY", "NVIDIA_API_KEY"}
