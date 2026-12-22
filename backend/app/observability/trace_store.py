"""Read saved traces: index rows, one trace, text search, zip download.

Lists, filters, search and the Price Tracer read **index rows**, never whole
traces. Rows never change, so parsed index files are cached by (size, mtime).
"""

from __future__ import annotations

import io
import json
import logging
import threading
import zipfile
from pathlib import Path
from typing import Any

from app.observability import trace_config
from app.observability.request_ids import valid_trace_id
from app.observability.trace_sink import FOLDER_RE

logger = logging.getLogger("sift.trace")

MAX_LIST = 200
DEFAULT_SEARCH_RUNS = 60
MAX_SEARCH_RUNS = 500
MAX_MATCHES_PER_RUN = 8
SNIPPET_RADIUS = 80
MAX_ZIP_TRACES = 200

_cache_lock = threading.Lock()
_file_cache: dict[Path, tuple[tuple[int, float], list[dict[str, Any]]]] = {}


def index_files() -> list[Path]:
    """Rotated backups oldest first, then the live index."""
    path = trace_config.index_file()
    files = [
        path.with_name(f"{path.name}.{i}")
        for i in range(trace_config.index_backups(), 0, -1)
    ]
    files.append(path)
    return [f for f in files if f.exists()]


def _read_rows(path: Path) -> list[dict[str, Any]]:
    try:
        stat = path.stat()
    except OSError:
        return []
    key = (stat.st_size, stat.st_mtime)
    with _cache_lock:
        cached = _file_cache.get(path)
        if cached is not None and cached[0] == key:
            return cached[1]
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("trace_id"):
                rows.append(row)
    with _cache_lock:
        _file_cache[path] = (key, rows)
    return rows


def iter_index_rows() -> list[dict[str, Any]]:
    """Every index row, oldest first; the newest row wins for a repeated id."""
    seen: dict[str, dict[str, Any]] = {}
    for path in index_files():
        for row in _read_rows(path):
            seen[row["trace_id"]] = row
    return sorted(seen.values(), key=lambda r: str(r.get("started_at") or ""))


def _matches_request(row: dict[str, Any], request_id: str) -> bool:
    return request_id in (
        row.get("correlation_id"),
        row.get("origin_trace_id"),
        row.get("trace_id"),
        row.get("caller_trace_id"),
        row.get("session_id"),
    )


def list_rows(
    *,
    limit: int = 50,
    content_type: str | None = None,
    parent_task_id: str | None = None,
    status: str | None = None,
    exclude_light: bool = False,
) -> list[dict[str, Any]]:
    rows = iter_index_rows()
    out: list[dict[str, Any]] = []
    for row in reversed(rows):
        if content_type and row.get("content_type") != content_type:
            continue
        if parent_task_id and not _matches_request(row, parent_task_id):
            continue
        if status and row.get("status") != status:
            continue
        if exclude_light and row.get("light"):
            continue
        out.append(row)
        if len(out) >= max(1, min(limit, MAX_LIST)):
            break
    return out


def find_row(trace_id: str) -> dict[str, Any] | None:
    if not valid_trace_id(trace_id):
        return None
    tid = trace_id.lower()
    for row in reversed(iter_index_rows()):
        if str(row["trace_id"]).startswith(tid):
            return row
    return None


def run_dir(row: dict[str, Any]) -> Path | None:
    folder = row.get("folder")
    if not folder or not FOLDER_RE.match(str(folder)):
        return None
    path = trace_config.trace_dir() / str(folder)
    return path if path.is_dir() else None


def load_trace(trace_id: str) -> dict[str, Any] | None:
    row = find_row(trace_id)
    if row is None:
        return None
    folder = run_dir(row)
    if folder is None:
        return None
    try:
        return json.loads((folder / "_trace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("tracing: unreadable trace %s", row.get("folder"))
        return None


def read_text(trace_id: str, filename: str) -> str | None:
    row = find_row(trace_id)
    folder = run_dir(row) if row else None
    if folder is None:
        return None
    try:
        return (folder / filename).read_text(encoding="utf-8")
    except OSError:
        return None


def stage_files(trace_id: str) -> list[dict[str, Any]] | None:
    row = find_row(trace_id)
    folder = run_dir(row) if row else None
    if folder is None:
        return None
    return [
        {"file": p.name, "bytes": p.stat().st_size}
        for p in sorted(folder.iterdir())
        if p.is_file()
    ]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def _snippet(text: str, at: int, size: int) -> str:
    start = max(0, at - SNIPPET_RADIUS)
    end = min(len(text), at + size + SNIPPET_RADIUS)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end].replace("\n", " ") + suffix


def _span_matches(
    span: dict[str, Any], needle: str, path: list[str], out: list[dict[str, Any]]
) -> int:
    count = 0
    here = path + [span.get("name", "?")]
    for field in ("inputs", "outputs", "attributes", "error"):
        value = span.get(field)
        if not value:
            continue
        text = json.dumps(value, ensure_ascii=False, default=str)
        lowered = text.lower()
        at = lowered.find(needle)
        while at != -1:
            count += 1
            if len(out) < MAX_MATCHES_PER_RUN:
                out.append(
                    {
                        "where": f"{' > '.join(here)} · {field}",
                        "span_id": span.get("span_id"),
                        "snippet": _snippet(text, at, len(needle)),
                    }
                )
            at = lowered.find(needle, at + len(needle))
    for child in span.get("children") or []:
        count += _span_matches(child, needle, here, out)
    return count


def search(
    q: str,
    *,
    limit: int = 50,
    content_type: str | None = None,
    max_runs: int = DEFAULT_SEARCH_RUNS,
    exclude_light: bool = False,
) -> dict[str, Any]:
    needle = (q or "").strip().lower()
    max_runs = max(1, min(max_runs, MAX_SEARCH_RUNS))
    rows = [
        r
        for r in reversed(iter_index_rows())
        if (not content_type or r.get("content_type") == content_type)
        and not (exclude_light and r.get("light"))
    ]
    scanned = rows[:max_runs]
    results: list[dict[str, Any]] = []
    if needle:
        for row in scanned:
            matches: list[dict[str, Any]] = []
            count = 0
            head = " ".join(
                str(row.get(k) or "")
                for k in ("trace_id", "endpoint", "content_type", "correlation_id")
            )
            if needle in head.lower():
                count += 1
                matches.append({"where": "index", "span_id": None, "snippet": head})
            doc = None
            folder = run_dir(row)
            if folder is not None:
                try:
                    doc = json.loads(
                        (folder / "_trace.json").read_text(encoding="utf-8")
                    )
                except (OSError, ValueError):
                    doc = None
            if doc is not None:
                count += _span_matches(doc.get("root") or {}, needle, [], matches)
            if count:
                results.append({**row, "match_count": count, "matches": matches})
            if len(results) >= min(limit, MAX_LIST):
                break
    return {
        "query": q,
        "scanned_runs": len(scanned),
        "truncated": len(rows) > len(scanned),
        "count": len(results),
        "results": results,
    }


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def zip_bytes(
    trace_id: str | None = None, *, limit: int = MAX_ZIP_TRACES
) -> bytes | None:
    if trace_id:
        row = find_row(trace_id)
        rows = [row] if row else []
    else:
        rows = list(reversed(iter_index_rows()))[: max(1, min(limit, MAX_ZIP_TRACES))]
    folders = [f for f in (run_dir(r) for r in rows) if f is not None]
    if not folders:
        return None
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for folder in folders:
            for path in sorted(folder.iterdir()):
                if path.is_file():
                    zf.write(path, f"{folder.name}/{path.name}")
    return buf.getvalue()
