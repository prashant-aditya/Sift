"""Turn arbitrary Python values into small, JSON-safe, redacted trace values.

* Keys that look like secrets are replaced by ``***redacted***``, and so is the
  token inside a share link.
* ``full``: strings over ``TRACE_MAX_FIELD_CHARS`` keep their head and end with
  ``…[truncated N chars]`` (Traces-ui parses that marker). Lists keep 50 items.
* ``summary``: strings over 240 chars become ``{len, sha1_8, preview}``. Lists
  keep 10 items.
* Long numeric vectors (embeddings) become ``<vector[384]>``.
* Nesting stops at depth 6. Anything unknown goes through ``str()``.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import math
import re
import uuid
from datetime import date, datetime
from pathlib import PurePath
from typing import Any

from app.observability import trace_config

REDACTED = "***redacted***"
_SECRET_KEY_RE = re.compile(
    r"(?i)(api[_-]?key|secret|(?:^|[_-])token$|authorization|password|passwd|credential"
    r"|^share$)"
)
# A session's share link opens the session for whoever holds it.
_SHARE_LINK_RE = re.compile(r"(?i)([?&]share=)[^&#\s\"'<>]+")
MAX_DEPTH = 6
FULL_LIST_ITEMS = 50
SUMMARY_LIST_ITEMS = 10
SUMMARY_PREVIEW_CHARS = 240
MAX_DICT_KEYS = 200
VECTOR_MIN_LEN = 32


def truncation_marker(dropped: int) -> str:
    return f"…[truncated {dropped} chars]"


def is_secret_key(key: Any) -> bool:
    return isinstance(key, str) and bool(_SECRET_KEY_RE.search(key))


def truncate_text(text: str, limit: int | None = None) -> str:
    limit = limit if limit is not None else trace_config.max_field_chars()
    if len(text) <= limit:
        return text
    return text[:limit] + truncation_marker(len(text) - limit)


def _summarize_text(text: str) -> Any:
    if len(text) <= SUMMARY_PREVIEW_CHARS:
        return text
    return {
        "len": len(text),
        "sha1_8": hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:8],
        "preview": text[:SUMMARY_PREVIEW_CHARS],
    }


def _is_vector(items: list | tuple) -> bool:
    if len(items) < VECTOR_MIN_LEN:
        return False
    return all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in items[:64]
    )


def capture(value: Any, *, level: str | None = None, _depth: int = 0) -> Any:
    """Return a JSON-safe copy of ``value`` under the capture ``level``."""
    level = level or trace_config.capture_level()
    if level == "off":
        return None
    try:
        return _capture(value, level, _depth)
    except Exception as exc:  # tracing never breaks a request
        return f"<uncapturable {type(value).__name__}: {exc}>"


def _capture(value: Any, level: str, depth: int) -> Any:
    if value is None or isinstance(value, bool) or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, str):
        value = _SHARE_LINK_RE.sub(rf"\1{REDACTED}", value)
        return _summarize_text(value) if level == "summary" else truncate_text(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(value)} bytes>"
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (uuid.UUID, PurePath)):
        return str(value)
    if isinstance(value, enum.Enum):
        return _capture(value.value, level, depth)

    if depth >= MAX_DEPTH:
        return truncate_text(str(value), 200)

    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= MAX_DICT_KEYS:
                out["…"] = f"[{len(value) - MAX_DICT_KEYS} more keys]"
                break
            key = str(k)
            out[key] = REDACTED if is_secret_key(key) else _capture(v, level, depth + 1)
        return out

    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value)
        if _is_vector(items):
            return f"<vector[{len(items)}]>"
        cap = SUMMARY_LIST_ITEMS if level == "summary" else FULL_LIST_ITEMS
        out_list = [_capture(v, level, depth + 1) for v in items[:cap]]
        if len(items) > cap:
            out_list.append(f"…[{len(items) - cap} more of {len(items)}]")
        return out_list

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):  # pydantic v2
        return _capture(model_dump(), level, depth)
    as_dict = getattr(value, "dict", None)
    if callable(as_dict) and hasattr(value, "__fields__"):  # pydantic v1
        return _capture(as_dict(), level, depth)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _capture(
            {f.name: getattr(value, f.name) for f in dataclasses.fields(value)},
            level,
            depth,
        )

    tolist = getattr(value, "tolist", None)
    if callable(tolist) and hasattr(value, "shape"):  # numpy arrays
        return f"<array shape={tuple(value.shape)}>"

    return truncate_text(str(value), 2_000)


def capture_fields(fields: dict[str, Any], *, level: str | None = None) -> dict:
    """Capture each value of ``fields``; secret-looking keys are redacted."""
    out: dict[str, Any] = {}
    for key, val in fields.items():
        out[key] = REDACTED if is_secret_key(key) else capture(val, level=level)
    return out


def safe_len(value: Any) -> int | None:
    """``len(value)`` or ``None``; annotation code must never raise."""
    try:
        return len(value)
    except Exception:
        return None
