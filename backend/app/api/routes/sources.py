"""Public list of research sources (built-in adapters and plugins)."""

from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.sources.registry import SourceRegistry

router = APIRouter(prefix="/api/v1", tags=["sources"])


class SourceInfo(BaseModel):
    name: str
    display_name: str
    description: str
    kind: Literal["builtin", "plugin"]
    available: bool
    # Why an unavailable source cannot be searched (e.g. missing API key).
    unavailable_reason: Optional[str] = None


@router.get("/sources", response_model=list[SourceInfo])
async def list_sources(request: Request) -> list[SourceInfo]:
    """Every registered source, available or not, built-ins first."""
    registry: SourceRegistry = (
        getattr(request.app.state, "source_registry", None) or SourceRegistry()
    )
    out: list[SourceInfo] = []
    for adapter in registry.get_all():
        available = adapter.is_available()
        out.append(
            SourceInfo(
                name=adapter.name,
                display_name=adapter.display_name,
                description=adapter.description,
                kind="plugin" if adapter.kind == "plugin" else "builtin",
                available=available,
                unavailable_reason=None
                if available
                else (adapter.unavailable_reason() or "not available"),
            )
        )
    out.sort(key=lambda s: (s.kind != "builtin",))
    return out
