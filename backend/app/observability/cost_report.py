"""The Price Tracer report, computed purely from index rows.

It reads each row's ``llm_usage`` roll-up (never the span tree), so the numbers
stay right even when the span limit dropped steps.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from app.observability.pricing import canonical_provider
from app.observability.tracing import LATENCY_EDGES_MS

TOP_SERIES = 6
TOP_RUNS = 20
# Run attributes copied onto each "most expensive runs" entry when present, so
# the viewer can show what the run was about (the research question).
TOP_RUN_ATTRS = ("query", "session_id", "user_id")
_SUM_FIELDS = (
    "calls",
    "errors",
    "unpriced_calls",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
    "cost_usd",
    "total_ms",
)


def parse_time(value: str | None, *, end_of_day: bool = False) -> datetime | None:
    """ISO date or datetime (``Z`` allowed) → aware UTC datetime."""
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        if len(text) == 10:
            day = datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
            return day + timedelta(days=1) if end_of_day else day
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return (
        dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def p95_from_hist(hist: list[int], max_ms: int | None = None) -> int | None:
    total = sum(hist)
    if not total:
        return None
    target = math.ceil(0.95 * total)
    running = 0
    for i, count in enumerate(hist):
        running += count
        if running >= target:
            edge = LATENCY_EDGES_MS[i] if i < len(LATENCY_EDGES_MS) else None
            if edge is None:
                return max_ms
            return min(edge, max_ms) if max_ms else edge
    return max_ms


def _bucket_start(dt: datetime, bucket: str) -> datetime:
    if bucket == "hour":
        return dt.replace(minute=0, second=0, microsecond=0)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _empty_acc() -> dict[str, Any]:
    acc: dict[str, Any] = {f: 0 for f in _SUM_FIELDS}
    acc["cost_usd"] = 0.0
    acc["max_ms"] = 0
    acc["latency_hist"] = [0] * (len(LATENCY_EDGES_MS) + 1)
    return acc


def _add(acc: dict[str, Any], group: dict[str, Any]) -> None:
    for field in _SUM_FIELDS:
        acc[field] += group.get(field) or 0
    acc["max_ms"] = max(acc["max_ms"], int(group.get("max_ms") or 0))
    hist = group.get("latency_hist")
    if isinstance(hist, list) and len(hist) == len(acc["latency_hist"]):
        acc["latency_hist"] = [
            a + int(b or 0) for a, b in zip(acc["latency_hist"], hist)
        ]


def _finish(acc: dict[str, Any], total_cost: float) -> dict[str, Any]:
    calls = acc["calls"] or 0
    out = {
        k: v for k, v in acc.items() if k not in {"latency_hist", "total_ms", "max_ms"}
    }
    out["cost_usd"] = round(acc["cost_usd"], 6)
    out["share"] = round(acc["cost_usd"] / total_cost, 4) if total_cost else 0.0
    out["avg_ms"] = int(acc["total_ms"] / calls) if calls else None
    out["p95_ms"] = p95_from_hist(acc["latency_hist"], acc["max_ms"])
    out["avg_cost_per_call"] = round(acc["cost_usd"] / calls, 8) if calls else None
    return out


def _row_time(row: dict[str, Any]) -> datetime | None:
    return parse_time(str(row.get("started_at") or ""))


def default_range(
    start: datetime | None, end: datetime | None, *, max_days: int
) -> tuple[datetime, datetime]:
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(days=7)
    if start >= end:
        start = end - timedelta(days=1)
    if end - start > timedelta(days=max_days):
        start = end - timedelta(days=max_days)
    return start, end


def build_cost_report(
    rows: list[dict[str, Any]],
    *,
    start: datetime,
    end: datetime,
    bucket: str | None = None,
    content_type: str | None = None,
    model: str | None = None,
    provider: str | None = None,
    user_id: str | None = None,
    storage: str = "local",
) -> dict[str, Any]:
    bucket = (
        bucket
        if bucket in {"hour", "day"}
        else ("hour" if end - start <= timedelta(days=2) else "day")
    )
    want_provider = canonical_provider(provider) if provider else None

    by_model: dict[tuple[str, str], dict[str, Any]] = defaultdict(_empty_acc)
    by_step: dict[str, dict[str, Any]] = defaultdict(_empty_acc)
    step_models: dict[str, set[str]] = defaultdict(set)
    matrix: dict[tuple[str, str], float] = defaultdict(float)
    by_api: dict[tuple[str, str], dict[str, Any]] = {}
    configs: dict[tuple, dict[str, Any]] = {}
    series: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    calls_per_bucket: dict[str, int] = defaultdict(int)
    runs_per_bucket: dict[str, int] = defaultdict(int)
    total = _empty_acc()
    top: list[dict[str, Any]] = []
    seen_types: set[str] = set()
    seen_models: set[str] = set()
    seen_providers: set[str] = set()
    scanned = 0
    runs = 0
    runs_with_llm = 0
    failed_runs = 0

    for row in rows:
        when = _row_time(row)
        if when is None or when < start or when >= end:
            continue
        scanned += 1
        ctype = str(row.get("content_type") or "other")
        seen_types.add(ctype)
        if content_type and ctype != content_type:
            continue
        if user_id and str(row.get("user_id") or "") != user_id:
            continue

        groups = []
        for g in row.get("llm_usage") or []:
            g_provider = (
                canonical_provider(g.get("provider"), g.get("model")) or "unknown"
            )
            g_model = str(g.get("model") or "unknown")
            seen_models.add(g_model)
            seen_providers.add(g_provider)
            if model and g_model != model:
                continue
            if want_provider and g_provider != want_provider:
                continue
            groups.append((g_provider, g_model, g))
        if (model or provider) and not groups:
            continue

        runs += 1
        failed = row.get("status") == "error"
        failed_runs += 1 if failed else 0
        bkey = iso(_bucket_start(when, bucket))
        runs_per_bucket[bkey] += 1
        run_cost = 0.0
        run_calls = 0
        run_in = 0
        run_out = 0
        for g_provider, g_model, g in groups:
            step = str(g.get("step") or "?")
            _add(total, g)
            _add(by_model[(g_provider, g_model)], g)
            _add(by_step[step], g)
            step_models[step].add(g_model)
            cost = float(g.get("cost_usd") or 0.0)
            matrix[(step, g_model)] += cost
            series[g_model][bkey] += cost
            calls_per_bucket[bkey] += int(g.get("calls") or 0)
            ckey = (
                step,
                g.get("role"),
                g_provider,
                g_model,
                g.get("temperature"),
                g.get("max_tokens"),
                g.get("effort"),
            )
            cfg = configs.get(ckey)
            if cfg is None:
                cfg = configs[ckey] = _empty_acc()
            _add(cfg, g)
            run_cost += cost
            run_calls += int(g.get("calls") or 0)
            run_in += int(g.get("input_tokens") or 0)
            run_out += int(g.get("output_tokens") or 0)
        runs_with_llm += 1 if run_calls else 0

        api = str(row.get("api") or row.get("endpoint") or "?")
        akey = (api, ctype)
        a = by_api.get(akey)
        if a is None:
            a = by_api[akey] = {
                "api": api,
                "content_type": ctype,
                "runs": 0,
                "failed_runs": 0,
                "llm_calls": 0,
                "cost_usd": 0.0,
                "duration_ms": 0,
            }
        a["runs"] += 1
        a["failed_runs"] += 1 if failed else 0
        a["llm_calls"] += run_calls
        a["cost_usd"] += run_cost
        a["duration_ms"] += int(row.get("duration_ms") or 0)

        top.append(
            {
                "trace_id": row.get("trace_id"),
                "endpoint": row.get("endpoint"),
                "content_type": ctype,
                "started_at": row.get("started_at"),
                "duration_ms": row.get("duration_ms"),
                "status": row.get("status"),
                "cost_usd": round(run_cost, 6),
                "llm_calls": run_calls,
                "input_tokens": run_in,
                "output_tokens": run_out,
                "origin_trace_id": row.get("origin_trace_id"),
                **{k: row[k] for k in TOP_RUN_ATTRS if row.get(k) is not None},
            }
        )

    total_cost = total["cost_usd"]

    # Timeseries: one line per top model, the rest folded into "other".
    buckets: list[str] = []
    cursor = _bucket_start(start, bucket)
    step_delta = timedelta(hours=1) if bucket == "hour" else timedelta(days=1)
    while cursor < end and len(buckets) < 2000:
        buckets.append(iso(cursor))
        cursor += step_delta
    ranked_models = sorted(series, key=lambda m: -sum(series[m].values()))
    ts_series = [
        {"model": m, "values": [round(series[m].get(b, 0.0), 6) for b in buckets]}
        for m in ranked_models[:TOP_SERIES]
    ]
    if len(ranked_models) > TOP_SERIES:
        rest = ranked_models[TOP_SERIES:]
        ts_series.append(
            {
                "model": "other",
                "values": [
                    round(sum(series[m].get(b, 0.0) for m in rest), 6) for b in buckets
                ],
            }
        )

    model_rows = [
        {"provider": p, "model": m, **_finish(acc, total_cost)}
        for (p, m), acc in by_model.items()
    ]
    model_rows.sort(key=lambda r: -r["cost_usd"])
    step_rows = [
        {"step": s, **_finish(acc, total_cost), "models": sorted(step_models[s])}
        for s, acc in by_step.items()
    ]
    step_rows.sort(key=lambda r: -r["cost_usd"])
    matrix_steps = [r["step"] for r in step_rows]
    matrix_models = [r["model"] for r in model_rows]
    cells = [
        [round(matrix[(s, m)], 6) if (s, m) in matrix else None for m in matrix_models]
        for s in matrix_steps
    ]

    api_rows = []
    for a in by_api.values():
        api_rows.append(
            {
                **a,
                "cost_usd": round(a["cost_usd"], 6),
                "avg_cost": round(a["cost_usd"] / a["runs"], 8) if a["runs"] else 0.0,
                "avg_duration_ms": int(a["duration_ms"] / a["runs"])
                if a["runs"]
                else 0,
            }
        )
        api_rows[-1].pop("duration_ms")
    api_rows.sort(key=lambda r: -r["cost_usd"])

    config_rows = []
    for (step, role, prov, mdl, temp, max_tok, effort), acc in configs.items():
        calls = acc["calls"] or 1
        config_rows.append(
            {
                "step": step,
                "role": role,
                "provider": prov,
                "model": mdl,
                "temperature": temp,
                "max_tokens": max_tok,
                "effort": effort,
                "calls": acc["calls"],
                "errors": acc["errors"],
                "unpriced_calls": acc["unpriced_calls"],
                "cost_usd": round(acc["cost_usd"], 6),
                "avg_input_tokens": int(acc["input_tokens"] / calls),
                "avg_output_tokens": int(acc["output_tokens"] / calls),
                "avg_ms": int(acc["total_ms"] / calls),
                "p95_ms": p95_from_hist(acc["latency_hist"], acc["max_ms"]),
            }
        )
    config_rows.sort(key=lambda r: (-r["cost_usd"], r["step"]))

    top.sort(key=lambda r: -(r["cost_usd"] or 0.0))
    input_tokens = total["input_tokens"]
    kpis = {
        "runs": runs,
        "runs_with_llm": runs_with_llm,
        "failed_runs": failed_runs,
        "llm_calls": total["calls"],
        "errors": total["errors"],
        "unpriced_calls": total["unpriced_calls"],
        "cost_usd": round(total_cost, 6),
        "input_tokens": input_tokens,
        "output_tokens": total["output_tokens"],
        "cached_input_tokens": total["cached_input_tokens"],
        "reasoning_tokens": total["reasoning_tokens"],
        "llm_ms": total["total_ms"],
        "avg_cost_per_run": round(total_cost / runs, 8) if runs else 0.0,
        "avg_ms_per_call": int(total["total_ms"] / total["calls"])
        if total["calls"]
        else None,
        "p95_ms": p95_from_hist(total["latency_hist"], total["max_ms"]),
        "cache_ratio": round(total["cached_input_tokens"] / input_tokens, 4)
        if input_tokens
        else 0.0,
    }
    return {
        "scanned_runs": scanned,
        "storage": storage,
        "range": {"from": iso(start), "to": iso(end), "bucket": bucket},
        "kpis": kpis,
        "timeseries": {
            "buckets": buckets,
            "series": ts_series,
            "calls": [calls_per_bucket.get(b, 0) for b in buckets],
            "runs": [runs_per_bucket.get(b, 0) for b in buckets],
        },
        "by_model": model_rows,
        "by_step": step_rows,
        "matrix": {"steps": matrix_steps, "models": matrix_models, "cells": cells},
        "by_api": api_rows,
        "step_config": config_rows,
        "top_runs": top[:TOP_RUNS],
        "filters": {
            "content_types": sorted(seen_types),
            "models": sorted(seen_models),
            "providers": sorted(seen_providers),
        },
    }


def unpriced_models(
    rows: list[dict[str, Any]], *, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """Models that were called in the range but have no rate-card price."""
    found: dict[tuple[str, str], int] = defaultdict(int)
    for row in rows:
        when = _row_time(row)
        if when is None or when < start or when >= end:
            continue
        for g in row.get("llm_usage") or []:
            if g.get("unpriced_calls"):
                key = (
                    canonical_provider(g.get("provider"), g.get("model")) or "unknown",
                    str(g.get("model")),
                )
                found[key] += int(g.get("unpriced_calls") or 0)
    return [
        {"provider": p, "model": m, "calls": n}
        for (p, m), n in sorted(found.items(), key=lambda kv: -kv[1])
    ]
