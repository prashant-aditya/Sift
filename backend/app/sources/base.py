from abc import ABC, abstractmethod
from datetime import datetime
from typing import Optional

import httpx
from pydantic import BaseModel, Field

from app.config import get_settings


class SourceResult(BaseModel):
    """A single result returned by a source adapter."""

    title: str
    url: str
    snippet: str
    raw_content: Optional[str] = None
    source_name: str
    published_date: Optional[datetime] = None
    metadata: dict = Field(default_factory=dict)


class SourceError(Exception):
    """A source refused or failed a request (blocked, rate-limited, down,
    timed out).

    The message is short and user-facing, e.g. ``"blocked (HTTP 403)"``.
    Callers report it for that source and do not retry.
    """


def http_error_message(exc: httpx.HTTPStatusError) -> str:
    """A short, user-facing description of an HTTP error response."""
    code = exc.response.status_code
    if code == 429:
        return f"rate limited (HTTP {code})"
    if code in (401, 403):
        return f"blocked (HTTP {code})"
    if code >= 500:
        return f"unavailable (HTTP {code})"
    return f"request rejected (HTTP {code})"


def source_headers(accept: str = "application/json") -> dict[str, str]:
    """Request headers for public APIs: a descriptive User-Agent
    (``SOURCE_USER_AGENT``), which Wikimedia and others require."""
    return {"User-Agent": get_settings().source_user_agent, "Accept": accept}


class SourceAdapter(ABC):
    """Abstract base for all source adapters.

    Subclasses must set ``name`` and ``display_name`` as class attributes and
    implement ``search`` and ``is_available``.

    ``search`` returns ``[]`` when the source simply has no results and
    raises :class:`SourceError` when the source refused or failed.
    """

    name: str
    display_name: str
    description: str = ""
    # "builtin" for adapters shipped with Sift, "plugin" for plugins/.
    kind: str = "builtin"
    max_results: int = 10
    timeout_seconds: int = 10

    @abstractmethod
    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> list[SourceResult]:
        """Run a search and return structured results."""
        ...

    @abstractmethod
    def is_available(self) -> bool:
        """Return ``True`` when the adapter is ready to serve requests."""
        ...

    def unavailable_reason(self) -> Optional[str]:
        """Why ``is_available()`` is false (e.g. missing credentials)."""
        return None
