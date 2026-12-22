"""Trace viewer API, read by Traces-ui (``/api/v1/traces``).

Literal routes are declared before ``/{trace_id}``. Every route is 404 unless
the viewer is on, 401 without a token and 403 for a non-viewer account.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import PlainTextResponse, Response

from app.api.trace_viewer_auth import (
    TraceViewer,
    get_trace_viewer,
    require_viewer_enabled,
)
from app.observability import cost_report, pricing, trace_config, trace_store
from app.observability.request_ids import valid_trace_id

router = APIRouter(
    prefix="/api/v1/traces",
    tags=["traces"],
    dependencies=[Depends(require_viewer_enabled)],
)


def _checked_id(trace_id: str) -> str:
    if not valid_trace_id(trace_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid trace id"
        )
    return trace_id


def _range(from_: Optional[str], to: Optional[str]) -> tuple[datetime, datetime]:
    start = cost_report.parse_time(from_)
    end = cost_report.parse_time(to, end_of_day=True)
    if (from_ and start is None) or (to and end is None):
        raise HTTPException(
            status_code=422, detail="from/to must be ISO dates or datetimes"
        )
    return cost_report.default_range(
        start, end, max_days=trace_config.dashboard_max_days()
    )


@router.get("")
def list_traces(
    limit: int = Query(50, ge=1, le=200),
    content_type: Optional[str] = None,
    parent_task_id: Optional[str] = None,
    status_: Optional[Literal["ok", "error"]] = Query(None, alias="status"),
    exclude_light: bool = Query(
        False, description="Leave out quick reads (page loads that only read data)"
    ),
    _viewer: TraceViewer = Depends(get_trace_viewer),
) -> dict[str, Any]:
    rows = trace_store.list_rows(
        limit=limit,
        content_type=content_type,
        parent_task_id=parent_task_id,
        status=status_,
        exclude_light=exclude_light,
    )
    return {
        "trace_dir": str(trace_config.trace_dir()),
        "index_file": str(trace_config.index_file()),
        "backend": trace_config.storage(),
        "enabled": trace_config.tracing_enabled(),
        "capture_level": trace_config.capture_level(),
        "count": len(rows),
        "traces": rows,
    }


@router.get("/search")
def search_traces(
    q: str = Query(..., min_length=1, max_length=200),
    limit: int = Query(50, ge=1, le=200),
    content_type: Optional[str] = None,
    max_runs: int = Query(
        trace_store.DEFAULT_SEARCH_RUNS, ge=1, le=trace_store.MAX_SEARCH_RUNS
    ),
    exclude_light: bool = False,
    _viewer: TraceViewer = Depends(get_trace_viewer),
) -> dict[str, Any]:
    return trace_store.search(
        q,
        limit=limit,
        content_type=content_type,
        max_runs=max_runs,
        exclude_light=exclude_light,
    )


@router.get("/costs")
def costs(
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = None,
    content_type: Optional[str] = None,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    user_id: Optional[str] = None,
    bucket: Optional[Literal["hour", "day"]] = None,
    _viewer: TraceViewer = Depends(get_trace_viewer),
) -> dict[str, Any]:
    start, end = _range(from_, to)
    return cost_report.build_cost_report(
        trace_store.iter_index_rows(),
        start=start,
        end=end,
        bucket=bucket,
        content_type=content_type,
        model=model,
        provider=provider,
        user_id=user_id,
        storage=trace_config.storage(),
    )


@router.get("/rate-card")
def rate_card(
    from_: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = None,
    _viewer: TraceViewer = Depends(get_trace_viewer),
) -> dict[str, Any]:
    start, end = _range(from_, to)
    return {
        "verified_on": pricing.PRICES_VERIFIED_ON,
        "rows": pricing.rate_card_rows(datetime.now(timezone.utc).date()),
        "unpriced_models": cost_report.unpriced_models(
            trace_store.iter_index_rows(), start=start, end=end
        ),
    }


@router.get("/me")
def me(viewer: TraceViewer = Depends(get_trace_viewer)) -> dict[str, Any]:
    return {
        "email": viewer.email,
        "name": viewer.name,
        "org_id": None,
        "via": viewer.via,
    }


@router.get("/download")
def download(
    trace_id: Optional[str] = None,
    limit: int = Query(trace_store.MAX_ZIP_TRACES, ge=1, le=trace_store.MAX_ZIP_TRACES),
    _viewer: TraceViewer = Depends(get_trace_viewer),
) -> Response:
    if trace_id is not None:
        _checked_id(trace_id)
    data = trace_store.zip_bytes(trace_id, limit=limit)
    if data is None:
        raise HTTPException(status_code=404, detail="No saved traces")
    name = f"sift-trace-{trace_id}.zip" if trace_id else "sift-traces.zip"
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/{trace_id}")
def get_trace(
    trace_id: str, _viewer: TraceViewer = Depends(get_trace_viewer)
) -> dict[str, Any]:
    doc = trace_store.load_trace(_checked_id(trace_id))
    if doc is None:
        raise HTTPException(status_code=404, detail="Trace not found")
    return doc


@router.get("/{trace_id}/tree", response_class=PlainTextResponse)
def get_tree(trace_id: str, _viewer: TraceViewer = Depends(get_trace_viewer)) -> str:
    text = trace_store.read_text(_checked_id(trace_id), "_summary.txt")
    if text is None:
        raise HTTPException(status_code=404, detail="Trace not found")
    return text


@router.get("/{trace_id}/stages")
def get_stages(
    trace_id: str, _viewer: TraceViewer = Depends(get_trace_viewer)
) -> dict[str, Any]:
    files = trace_store.stage_files(_checked_id(trace_id))
    if files is None:
        raise HTTPException(status_code=404, detail="Trace not found")
    return {"trace_id": trace_id, "files": files}
