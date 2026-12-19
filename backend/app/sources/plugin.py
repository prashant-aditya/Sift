"""Custom source plugins: a folder under ``plugins/`` adds a source.

A plugin folder holds a ``config.yaml`` (see :class:`PluginConfig`) and,
optionally, an ``__init__.py`` defining one :class:`SourcePlugin` subclass
for anything the declarative config cannot express.  With only a config,
:class:`SourcePlugin` itself calls a JSON search API described by the
config's ``search`` section.  See ``docs/custom-source-plugins.md``.
"""

from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional

import httpx
import yaml
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.resilience.rate_limiter import RateLimitConfig
from app.sources.base import (
    SourceAdapter,
    SourceError,
    SourceResult,
    http_error_message,
    source_headers,
)

logger = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_TAG_RE = re.compile(r"<[^>]+>")


class PluginConfigError(ValueError):
    """``config.yaml`` is missing, unreadable or invalid."""


class RateLimit(BaseModel):
    requests_per_second: float = Field(1.0, gt=0, le=100)
    burst: int = Field(5, ge=1, le=1000)


class AuthConfig(BaseModel):
    """How the plugin authenticates.

    ``api_key`` sends the value of ``env_var`` as the query parameter
    ``param`` or, when ``header`` is set, as that header.  ``bearer`` sends
    ``Authorization: Bearer <value>``.  ``oauth`` needs a plugin class that
    overrides :meth:`SourcePlugin.auth_headers`.
    """

    type: Literal["none", "api_key", "bearer", "oauth"] = "none"
    env_var: Optional[str] = None
    param: Optional[str] = None
    header: Optional[str] = None
    # Optional keys (e.g. Stack Exchange's quota key) leave the source
    # usable without the variable; required ones make it unavailable.
    required: bool = True


class FieldMap(BaseModel):
    """Dotted paths into each result item."""

    title: str = "title"
    url: str = "url"
    snippet: Optional[str] = None
    content: Optional[str] = None
    published: Optional[str] = None
    metadata: dict[str, str] = Field(default_factory=dict)


class SearchSpec(BaseModel):
    """A JSON search API: ``GET {base_url}{path}?{params}``.

    In ``params`` values, ``{query}`` and ``{max_results}`` are substituted.
    ``results_path`` is a dotted path to the list of items in the response.
    """

    path: str = ""
    method: Literal["GET"] = "GET"
    params: dict[str, Any] = Field(default_factory=dict)
    results_path: str = ""
    fields: FieldMap = Field(default_factory=FieldMap)
    strip_html: bool = True


class PluginConfig(BaseModel):
    """The ``config.yaml`` schema."""

    name: str
    display_name: str
    description: str = ""
    base_url: str
    rate_limit: RateLimit = Field(default_factory=RateLimit)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    search: Optional[SearchSpec] = None
    max_results: int = Field(5, ge=1, le=50)
    timeout_seconds: float = Field(10, gt=0, le=60)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        if not _NAME_RE.match(value):
            raise ValueError(
                "must be 2-40 characters: lowercase letters, digits and _, "
                "starting with a letter"
            )
        return value

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, value: str) -> str:
        if not value.startswith(("https://", "http://")):
            raise ValueError("must start with https:// or http://")
        return value.rstrip("/")


def load_plugin_config(config_path: str | Path) -> PluginConfig:
    path = Path(config_path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PluginConfigError(f"{path}: not found") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise PluginConfigError(f"{path}: unreadable ({exc})") from exc
    if not isinstance(raw, dict):
        raise PluginConfigError(f"{path}: expected a mapping at the top level")
    try:
        return PluginConfig.model_validate(raw)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        )
        raise PluginConfigError(f"{path}: {problems}") from exc


def dig(data: Any, path: str | None) -> Any:
    """Follow a dotted path (``"data.items"``, ``"owner.name"``) into nested
    dicts and lists; ``None`` when any step is missing."""
    if not path:
        return data
    current = data
    for part in path.split("."):
        if isinstance(current, dict):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return None
        if current is None:
            return None
    return current


def clean_text(value: Any, *, strip_html: bool) -> str:
    if value is None:
        return ""
    text = str(value)
    if strip_html:
        text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text)
    # Tags replaced by spaces leave "word ." behind.
    return re.sub(r" ([.,;:!?])", r"\1", text).strip()


def parse_published(value: Any) -> Optional[datetime]:
    """Unix seconds or an ISO-8601 string."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


class SourcePlugin(SourceAdapter):
    """A source defined by a plugin folder.

    Subclasses may override :meth:`search` entirely, or just
    :meth:`build_params`, :meth:`parse_item` or :meth:`auth_headers`.
    """

    kind = "plugin"

    def __init__(self, config: PluginConfig, plugin_dir: Path | None = None) -> None:
        self.config = config
        self.plugin_dir = plugin_dir
        self.name = config.name
        self.display_name = config.display_name
        self.description = config.description
        self.max_results = config.max_results
        self.timeout_seconds = int(config.timeout_seconds)

    @classmethod
    def from_config(cls, config_path: str | Path) -> "SourcePlugin":
        path = Path(config_path)
        return cls(load_plugin_config(path), plugin_dir=path.parent)

    # --- availability -------------------------------------------------

    def _secret(self) -> Optional[str]:
        env_var = self.config.auth.env_var
        return os.environ.get(env_var) if env_var else None

    def unavailable_reason(self) -> Optional[str]:
        cfg = self.config
        if not cfg.enabled:
            return "disabled in config.yaml"
        if (
            cfg.auth.type == "oauth"
            and type(self).auth_headers is SourcePlugin.auth_headers
        ):
            return "oauth plugins must implement auth_headers()"
        if (
            cfg.auth.type in ("api_key", "bearer")
            and cfg.auth.required
            and not self._secret()
        ):
            return f"needs {cfg.auth.env_var}"
        if cfg.search is None and type(self).search is SourcePlugin.search:
            return "config.yaml has no search section and the plugin has no search()"
        return None

    def is_available(self) -> bool:
        return self.unavailable_reason() is None

    def rate_limit(self) -> RateLimitConfig:
        rl = self.config.rate_limit
        return RateLimitConfig(
            tokens_per_second=rl.requests_per_second, capacity=float(rl.burst)
        )

    # --- request building ---------------------------------------------

    def auth_headers(self) -> dict[str, str]:
        auth = self.config.auth
        secret = self._secret()
        if not secret:
            return {}
        if auth.type == "bearer":
            return {"Authorization": f"Bearer {secret}"}
        if auth.type == "api_key" and auth.header:
            return {auth.header: secret}
        return {}

    def build_params(self, query: str, max_results: int) -> dict[str, Any]:
        spec = self.config.search or SearchSpec()
        params: dict[str, Any] = {}
        for key, value in spec.params.items():
            if isinstance(value, str):
                value = value.replace("{query}", query).replace(
                    "{max_results}", str(max_results)
                )
            params[key] = value
        auth = self.config.auth
        secret = self._secret()
        if auth.type == "api_key" and auth.param and secret:
            params[auth.param] = secret
        return params

    def parse_item(self, item: dict[str, Any]) -> Optional[SourceResult]:
        spec = self.config.search or SearchSpec()
        fields = spec.fields
        url = str(dig(item, fields.url) or "").strip()
        if not url.startswith(("http://", "https://")):
            return None
        title = clean_text(dig(item, fields.title), strip_html=spec.strip_html)
        snippet = clean_text(
            dig(item, fields.snippet) if fields.snippet else "",
            strip_html=spec.strip_html,
        )
        content = (
            clean_text(dig(item, fields.content), strip_html=spec.strip_html)
            if fields.content
            else ""
        )
        published = (
            parse_published(dig(item, fields.published)) if fields.published else None
        )
        metadata = {key: dig(item, path) for key, path in fields.metadata.items()}
        return SourceResult(
            title=title or url,
            url=url,
            snippet=snippet or content[:300],
            raw_content=content or None,
            source_name=self.name,
            published_date=published,
            metadata={k: v for k, v in metadata.items() if v is not None},
        )

    # --- search -------------------------------------------------------

    async def search(
        self, query: str, max_results: Optional[int] = None
    ) -> list[SourceResult]:
        reason = self.unavailable_reason()
        if reason:
            raise SourceError(reason)
        spec = self.config.search
        if spec is None:  # pragma: no cover - guarded by unavailable_reason
            raise SourceError("no search configured")
        limit = int(max_results or self.max_results)
        headers = {**source_headers(), **self.auth_headers()}
        try:
            async with httpx.AsyncClient(
                timeout=self.config.timeout_seconds, headers=headers
            ) as client:
                resp = await client.get(
                    f"{self.config.base_url}{spec.path}",
                    params=self.build_params(query, limit),
                )
                resp.raise_for_status()
                payload = resp.json()
        except httpx.TimeoutException as exc:
            raise SourceError("timed out") from exc
        except httpx.HTTPStatusError as exc:
            raise SourceError(http_error_message(exc)) from exc
        except httpx.HTTPError as exc:
            raise SourceError("unreachable") from exc
        except ValueError as exc:
            raise SourceError("response was not JSON") from exc

        items = dig(payload, spec.results_path)
        if not isinstance(items, list):
            logger.warning(
                "Plugin %s: results_path %r did not point at a list",
                self.name,
                spec.results_path,
            )
            return []
        results: list[SourceResult] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            parsed = self.parse_item(item)
            if parsed is not None:
                results.append(parsed)
            if len(results) >= limit:
                break
        return results
