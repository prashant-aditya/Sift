"""Write a finished trace to local disk.

Layout under ``TRACE_LOG_DIR`` (default ``logs/``)::

    sift_traces.jsonl                      index: one row per saved trace
    traces/<YYYYMMDDTHHMMSS>_<content_type>_<id8>/
        _summary.txt        the step tree (read this first)
        _llm_timing.txt     one row per LLM call
        _trace.json         the whole trace document
        00-api_request.json the root (00-task.json for tasks)
        01-<step>.json      one file per span; the dotted prefix is the seq path

The index row is appended **last**, so a reader never sees a row whose folder is
missing. The oldest folders are pruned past ``TRACE_KEEP_RUNS``. Quick reads
(``light-<type>`` in the folder name) are counted apart, ``TRACE_KEEP_LIGHT_RUNS``
per type, so page loads never push out research runs. The index is rotated past
``TRACE_INDEX_MAX_BYTES``.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.observability import trace_config, trace_render
from app.observability.span_log import format_duration

if TYPE_CHECKING:  # pragma: no cover
    from app.observability.tracing import Span, Trace

logger = logging.getLogger("sift.trace")

_index_lock = threading.Lock()
_SLUG_RE = re.compile(r"[^A-Za-z0-9_.:-]+")
FOLDER_RE = re.compile(r"^\d{8}T\d{6}_[A-Za-z0-9_.-]+_[0-9a-f]{8}$")
LIGHT_PREFIX = "light-"
# Between "<stamp>_" and "_<id8>".
_TYPE_SLICE = slice(16, -9)


def slug(text: str, limit: int = 60) -> str:
    cleaned = _SLUG_RE.sub("_", text).replace(":", "_").strip("_")
    return (cleaned or "step")[:limit]


def folder_name(trace: Trace) -> str:
    stamp = trace.started_dt.strftime("%Y%m%dT%H%M%S")
    prefix = LIGHT_PREFIX if trace.light else ""
    return f"{stamp}_{prefix}{slug(trace.content_type, 40)}_{trace.trace_id[:8]}"


def _json_dump(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )


def _step_file(
    span: Span, trace: Trace, doc_span: dict[str, Any]
) -> tuple[str, dict[str, Any]]:
    seq_path = span.seq_path()
    prefix = ".".join(f"{s:02d}" for s in seq_path)
    data: dict[str, Any] = {
        "seq": span.seq,
        "stage": span.name,
        "path": " > ".join(span.path()),
        "depth": span.depth,
        "status": doc_span.get("status"),
        "duration_ms": doc_span.get("duration_ms"),
        "duration": format_duration(doc_span.get("duration_ms")),
        "started_at": span.started_at,
        "trace_id": trace.trace_id,
        "correlation_id": trace.correlation_id,
        "span_id": span.span_id,
        "parent_id": span.parent_id,
    }
    for key in ("attributes", "inputs", "outputs", "error"):
        if doc_span.get(key):
            data[key] = doc_span[key]
    if doc_span.get("children"):
        data["children"] = [c["name"] for c in doc_span["children"]]
    data["seq_path"] = ".".join(str(s) for s in seq_path)
    return f"{prefix}-{slug(span.name)}.json", data


def _write_step_files(run_dir: Path, trace: Trace, doc: dict[str, Any]) -> None:
    root_doc = doc["root"]
    root_name = (
        "00-api_request.json"
        if trace.attributes.get("kind") == "http"
        else "00-task.json"
    )
    root_data = {k: v for k, v in root_doc.items() if k != "children"}
    root_data["children"] = [c["name"] for c in root_doc.get("children") or []]
    _json_dump(run_dir / root_name, root_data)

    by_id = {}

    def index(span_doc: dict[str, Any]) -> None:
        by_id[span_doc["span_id"]] = span_doc
        for child in span_doc.get("children") or []:
            index(child)

    index(root_doc)
    for span in trace.root.walk():
        if span is trace.root or span.span_id not in by_id:
            continue
        name, data = _step_file(span, trace, by_id[span.span_id])
        _json_dump(run_dir / name, data)


def _rotate_index(path: Path) -> None:
    backups = trace_config.index_backups()
    try:
        if not path.exists() or path.stat().st_size < trace_config.index_max_bytes():
            return
    except OSError:
        return
    if backups <= 0:
        path.unlink(missing_ok=True)
        return
    oldest = path.with_name(f"{path.name}.{backups}")
    oldest.unlink(missing_ok=True)
    for i in range(backups - 1, 0, -1):
        src = path.with_name(f"{path.name}.{i}")
        if src.exists():
            os.replace(src, path.with_name(f"{path.name}.{i + 1}"))
    os.replace(path, path.with_name(f"{path.name}.1"))


def append_index_row(row: dict[str, Any]) -> None:
    path = trace_config.index_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False, default=str) + "\n"
    with _index_lock:
        _rotate_index(path)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line)


def prune_runs(base: Path) -> int:
    try:
        folders = sorted(
            p for p in base.iterdir() if p.is_dir() and FOLDER_RE.match(p.name)
        )
    except OSError:
        return 0
    groups: dict[str, list[Path]] = {}
    for folder in folders:
        kind = folder.name[_TYPE_SLICE]
        groups.setdefault(kind if kind.startswith(LIGHT_PREFIX) else "", []).append(
            folder
        )
    removed = 0
    for kind, runs in groups.items():
        keep = trace_config.keep_light_runs() if kind else trace_config.keep_runs()
        for old in runs[: max(0, len(runs) - keep)]:
            shutil.rmtree(old, ignore_errors=True)
            removed += 1
    return removed


def write_trace(trace: Trace) -> str:
    """Write the run folder, then the index row; returns the folder name."""
    base = trace_config.trace_dir()
    name = folder_name(trace)
    run_dir = base / name
    run_dir.mkdir(parents=True, exist_ok=True)
    trace.folder = name
    doc = trace.to_dict()
    (run_dir / "_summary.txt").write_text(
        trace_render.render_tree(doc), encoding="utf-8"
    )
    (run_dir / "_llm_timing.txt").write_text(
        trace_render.render_llm_timing(doc), encoding="utf-8"
    )
    if trace_config.write_per_run_file():
        try:
            _write_step_files(run_dir, trace, doc)
        except Exception:
            logger.debug(
                "tracing: step files failed for %s", trace.trace_id, exc_info=True
            )
    _json_dump(run_dir / "_trace.json", doc)
    append_index_row(trace.index_row())
    prune_runs(base)
    logger.info(
        "trace saved %s (%s, %s spans, $%s)",
        name,
        format_duration(doc.get("duration_ms")),
        doc.get("span_count"),
        doc["summary"].get("estimated_cost_usd"),
    )
    return name
