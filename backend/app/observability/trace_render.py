"""Plain-text views of a trace document: the step tree and the LLM timing table.

Both take the trace *document* (``Trace.to_dict()`` or a saved ``_trace.json``),
so they work the same on a live trace and on one read back from disk.
"""

from __future__ import annotations

from typing import Any

from app.observability.span_log import format_duration

_TREE_WIDTH = 74
_SKIP_ATTRS = {"provider_raw", "unfinished"}
_LLM_HEAD_ATTRS = ("role", "model")


def _fmt_value(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.6g}"
    text = str(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _attr_text(span: dict[str, Any]) -> tuple[str, str]:
    attrs = span.get("attributes") or {}
    head = span["name"]
    if span["name"] == "llm_call":
        head += "".join(f" {k}={attrs[k]}" for k in _LLM_HEAD_ATTRS if attrs.get(k))
        rest = {k: v for k, v in attrs.items() if k not in _LLM_HEAD_ATTRS}
    else:
        rest = attrs
    parts = [
        f"{k}={_fmt_value(v)}"
        for k, v in rest.items()
        if v is not None and k not in _SKIP_ATTRS and not isinstance(v, (dict, list))
    ]
    return head, "  ".join(parts)


def _tree_lines(span: dict[str, Any], prefix: str, last: bool, out: list[str]) -> None:
    branch = "└─ " if last else "├─ "
    head, attrs = _attr_text(span)
    status = span.get("status", "ok")
    flag = (
        " [ERROR]" if status == "error" else " [SKIPPED]" if status == "skipped" else ""
    )
    label = f"{prefix}{branch}[{format_duration(span.get('duration_ms'))}] {head}"
    line = f"{label:<{_TREE_WIDTH}}{flag}"
    if attrs:
        line += f"  {attrs}"
    out.append(line.rstrip())
    child_prefix = prefix + ("   " if last else "│  ")
    error = span.get("error")
    if error:
        out.append(
            f"{child_prefix}   ! {error.get('type')}: {error.get('message', '')}"[:400]
        )
    children = span.get("children") or []
    for i, child in enumerate(children):
        _tree_lines(child, child_prefix, i == len(children) - 1, out)


def render_tree(doc: dict[str, Any]) -> str:
    root = doc.get("root") or {}
    header = f"{doc.get('endpoint', root.get('name', '?'))}"
    out = [
        f"{header:<{_TREE_WIDTH - 12}}[{format_duration(doc.get('duration_ms'))}]  {doc.get('status')}",
        f"  trace_id={doc.get('trace_id')}  correlation_id={doc.get('correlation_id')}"
        f"  content_type={doc.get('content_type')}  capture={doc.get('capture_level')}",
    ]
    if doc.get("origin_trace_id"):
        out.append(f"  origin_trace_id={doc['origin_trace_id']}")
    summary = doc.get("summary") or {}
    if summary:
        out.append(
            "  summary: "
            + "  ".join(f"{k}={_fmt_value(v)}" for k, v in summary.items())
        )
    if doc.get("dropped_spans"):
        out.append(
            f"  ! {doc['dropped_spans']} spans dropped (TRACE_MAX_SPANS); their cost still counts"
        )
    root_error = root.get("error")
    if root_error:
        out.append(
            f"  ! {root_error.get('type')}: {root_error.get('message', '')}"[:400]
        )
    children = root.get("children") or []
    for i, child in enumerate(children):
        _tree_lines(child, "", i == len(children) - 1, out)
    return "\n".join(out) + "\n"


def iter_spans(span: dict[str, Any], parents: tuple[str, ...] = ()):  # type: ignore[no-untyped-def]
    yield span, parents
    for child in span.get("children") or []:
        yield from iter_spans(child, parents + (span["name"],))


def render_llm_timing(doc: dict[str, Any]) -> str:
    rows = []
    for span, parents in iter_spans(doc.get("root") or {}):
        if span.get("name") != "llm_call":
            continue
        a = span.get("attributes") or {}
        step = " > ".join(list(parents[1:])[-3:] + ["llm_call"])
        rows.append(
            (
                a.get("llm_elapsed_ms") or span.get("duration_ms") or 0,
                str(a.get("role") or "-"),
                str(a.get("model") or "-"),
                "-" if a.get("temperature") is None else str(a.get("temperature")),
                int(a.get("input_tokens") or 0),
                int(a.get("output_tokens") or 0),
                float(a.get("estimated_cost") or 0.0),
                int(a.get("attempts") or 0),
                step,
                a.get("priced", True),
            )
        )
    head = (
        f"{'duration':>10}  {'role':<22}  {'model':<28}  {'temp':>4}  {'in':>7}  {'out':>7}"
        f"  {'cost $':>9}  {'try':>3}  step"
    )
    rule = "-" * 120
    lines = [head, rule]
    for ms, role, model, temp, tin, tout, cost, tries, step, priced in rows:
        cost_text = f"{cost:9.5f}" if priced else "  noprice"
        lines.append(
            f"{format_duration(ms):>10}  {role[:22]:<22}  {model[:28]:<28}  {temp:>4}  {tin:>7}"
            f"  {tout:>7}  {cost_text}  {tries:>3}  {step}"
        )
    lines.append(rule)
    total_ms = sum(r[0] for r in rows)
    lines.append(
        f"{format_duration(total_ms):>10}  {'TOTAL':<22}  {'(sum; parallel calls overlap)':<28}  {'':>4}"
        f"  {sum(r[4] for r in rows):>7}  {sum(r[5] for r in rows):>7}  {sum(r[6] for r in rows):9.5f}"
    )
    if doc.get("dropped_spans"):
        lines.append(
            "note: dropped spans are missing here; summary / llm_usage hold the true totals"
        )
    return "\n".join(lines) + "\n"
