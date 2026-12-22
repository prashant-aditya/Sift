"""Tracing settings, read from the environment on every call.

Every value is read with :func:`env` each time it is needed, so tests can flip a
setting with ``monkeypatch.setenv`` without rebuilding anything.

Hard gate: tracing and the viewer are off unless ``APP_ENV`` (or ``ENV``) is
``development`` or ``dev``. No ``TRACE_*`` flag overrides that, because traces
hold full prompts and user content.

``pydantic-settings`` reads ``.env`` for :class:`app.config.Settings` but does not
copy it into ``os.environ``, so :func:`env` falls back to the ``.env`` file for
keys that are not in the real environment.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}
_DEV_ENVS = {"development", "dev"}

CAPTURE_LEVELS = ("full", "summary", "off")


@lru_cache(maxsize=1)
def _file_env() -> dict[str, str]:
    try:
        from dotenv import dotenv_values

        return {k: v for k, v in dotenv_values(".env").items() if v is not None}
    except Exception:
        return {}


def env(name: str, default: str | None = None) -> str | None:
    """Return ``name`` from the environment, then ``.env``, then ``default``."""
    val = os.environ.get(name)
    if val is None or val == "":
        val = _file_env().get(name)
    if val is None or val == "":
        return default
    return val


def flag(name: str, default: bool) -> bool:
    val = (env(name) or "").strip().lower()
    if val in _TRUE:
        return True
    if val in _FALSE:
        return False
    return default


def integer(name: str, default: int, *, minimum: int = 0) -> int:
    try:
        return max(minimum, int(env(name) or default))
    except (TypeError, ValueError):
        return default


def app_env() -> str:
    return (env("APP_ENV") or env("ENV") or "").strip().lower()


def is_dev_env() -> bool:
    return app_env() in _DEV_ENVS


def tracing_enabled() -> bool:
    return is_dev_env() and flag("TRACE_ENABLED", True)


def viewer_enabled() -> bool:
    return is_dev_env() and flag("TRACE_VIEWER_ENABLED", True)


def scope() -> str:
    """``all`` traces everything; ``content`` skips quick reads and anything
    not registered in ``content_apis``."""
    val = (env("TRACE_SCOPE") or "all").strip().lower()
    return val if val in {"all", "content"} else "all"


def capture_level() -> str:
    val = (env("TRACE_CAPTURE_LEVEL") or "full").strip().lower()
    return val if val in CAPTURE_LEVELS else "full"


def max_field_chars() -> int:
    return integer("TRACE_MAX_FIELD_CHARS", 20_000, minimum=100)


def max_spans() -> int:
    return integer("TRACE_MAX_SPANS", 500, minimum=10)


def log_spans() -> bool:
    return flag("TRACE_LOG_SPANS", True)


def console_tree() -> bool:
    return flag("TRACE_CONSOLE_TREE", False)


def log_dir() -> Path:
    return Path(env("TRACE_LOG_DIR") or "logs")


def trace_dir() -> Path:
    explicit = env("TRACE_DIR")
    return Path(explicit) if explicit else log_dir() / "traces"


def index_file() -> Path:
    return log_dir() / "sift_traces.jsonl"


def keep_runs() -> int:
    return integer("TRACE_KEEP_RUNS", 200, minimum=1)


def keep_light_runs() -> int:
    """Quick reads kept **per type**, apart from ``TRACE_KEEP_RUNS``."""
    return integer("TRACE_KEEP_LIGHT_RUNS", 50, minimum=1)


def write_per_run_file() -> bool:
    return flag("TRACE_WRITE_PER_RUN_FILE", True)


def index_max_bytes() -> int:
    return integer("TRACE_INDEX_MAX_BYTES", 50 * 1024 * 1024, minimum=1024)


def index_backups() -> int:
    return integer("TRACE_INDEX_BACKUPS", 5, minimum=0)


def dashboard_max_days() -> int:
    return integer("TRACE_DASHBOARD_MAX_DAYS", 31, minimum=1)


def storage() -> str:
    """Where traces are written and read. Only local storage exists in Sift."""
    return "local"


# Published in .env.example, so it protects nothing.
_EXAMPLE_VIEWER_KEY = "change-me-long-random-string"


def viewer_key() -> str:
    """Shared dev key accepted by the viewer routes as a bearer token."""
    key = (env("TRACE_VIEWER_KEY") or "").strip()
    return "" if key == _EXAMPLE_VIEWER_KEY else key


def viewer_emails() -> set[str]:
    """Supabase accounts allowed to read traces (the ``traces_viewer`` list)."""
    raw = env("TRACE_VIEWER_EMAILS") or ""
    return {e.strip().lower() for e in raw.split(",") if e.strip()}
