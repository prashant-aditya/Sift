"""Discover source plugins and build the source registry.

Every sub-folder of the plugins directory with a ``config.yaml`` is a
plugin.  A broken plugin (bad config, import error, name clash) is skipped
with a warning; it never stops the app from starting.

Plugin code runs inside the API and worker processes: only put plugins you
trust in the plugins directory.
"""

from __future__ import annotations

import importlib.util
import inspect
import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from app.config import get_settings
from app.resilience.rate_limiter import DEFAULT_SOURCE_LIMITS, RateLimitConfig
from app.sources.arxiv import ArxivAdapter
from app.sources.base import SourceAdapter
from app.sources.duckduckgo import DuckDuckGoAdapter
from app.sources.hackernews import HackerNewsAdapter
from app.sources.plugin import PluginConfigError, SourcePlugin
from app.sources.reddit import RedditAdapter
from app.sources.registry import SourceRegistry
from app.sources.wikipedia import WikipediaAdapter

logger = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_MODULE_PREFIX = "sift_plugins"


@dataclass(frozen=True)
class SkippedPlugin:
    folder: str
    reason: str


def builtin_adapters() -> list[SourceAdapter]:
    return [
        DuckDuckGoAdapter(),
        WikipediaAdapter(),
        HackerNewsAdapter(),
        ArxivAdapter(),
        RedditAdapter(),
    ]


def plugins_dir() -> Path:
    configured = Path(get_settings().plugins_dir)
    return configured if configured.is_absolute() else _BACKEND_ROOT / configured


def _import_plugin_module(folder: Path) -> ModuleType:
    module_name = f"{_MODULE_PREFIX}.{folder.name}"
    spec = importlib.util.spec_from_file_location(
        module_name,
        folder / "__init__.py",
        submodule_search_locations=[str(folder)],
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {folder / '__init__.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise
    return module


def _plugin_class(folder: Path) -> type[SourcePlugin]:
    """The folder's ``SourcePlugin`` subclass, or ``SourcePlugin`` itself
    for config-only plugins."""
    if not (folder / "__init__.py").exists():
        return SourcePlugin
    module = _import_plugin_module(folder)
    classes = [
        obj
        for obj in vars(module).values()
        if inspect.isclass(obj)
        and issubclass(obj, SourcePlugin)
        and obj is not SourcePlugin
        and obj.__module__ == module.__name__
    ]
    if len(classes) > 1:
        names = ", ".join(sorted(c.__name__ for c in classes))
        raise ImportError(f"defines more than one SourcePlugin class ({names})")
    return classes[0] if classes else SourcePlugin


def discover_plugins(
    directory: Path | None = None,
    *,
    reserved: set[str] | frozenset[str] = frozenset(),
) -> tuple[list[SourcePlugin], list[SkippedPlugin]]:
    """Load every plugin folder in *directory* (default: ``PLUGINS_DIR``).

    Names in *reserved* (the built-in sources) cannot be reused.
    """
    root = directory or plugins_dir()
    loaded: list[SourcePlugin] = []
    skipped: list[SkippedPlugin] = []
    if not root.is_dir():
        return loaded, skipped

    taken = set(reserved)
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        if folder.name.startswith((".", "_")):
            continue
        config_path = folder / "config.yaml"
        if not config_path.exists():
            continue
        try:
            plugin_cls = _plugin_class(folder)
            plugin = plugin_cls.from_config(config_path)
        except PluginConfigError as exc:
            skipped.append(SkippedPlugin(folder.name, str(exc)))
            continue
        except Exception as exc:  # import errors, bugs in plugin code
            skipped.append(SkippedPlugin(folder.name, f"{type(exc).__name__}: {exc}"))
            continue
        if plugin.name in taken:
            skipped.append(
                SkippedPlugin(folder.name, f"source name {plugin.name!r} is taken")
            )
            continue
        taken.add(plugin.name)
        loaded.append(plugin)

    for skip in skipped:
        logger.warning("Skipping source plugin %r: %s", skip.folder, skip.reason)
    for plugin in loaded:
        logger.info(
            "Loaded source plugin %s (%s)%s",
            plugin.name,
            plugin.display_name,
            "" if plugin.is_available() else f": {plugin.unavailable_reason()}",
        )
    return loaded, skipped


def build_source_registry(directory: Path | None = None) -> SourceRegistry:
    """Built-in adapters plus every valid plugin."""
    registry = SourceRegistry()
    builtins = builtin_adapters()
    for adapter in builtins:
        registry.register(adapter)
    plugins, _ = discover_plugins(directory, reserved={a.name for a in builtins})
    for plugin in plugins:
        registry.register(plugin)
    return registry


def source_rate_limits(registry: SourceRegistry) -> dict[str, RateLimitConfig]:
    """The built-in limits plus each plugin's ``rate_limit``."""
    limits = dict(DEFAULT_SOURCE_LIMITS)
    for adapter in registry.get_all():
        if isinstance(adapter, SourcePlugin):
            limits[adapter.name] = adapter.rate_limit()
    return limits
