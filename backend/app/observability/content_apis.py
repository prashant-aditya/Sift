"""Which routes and Celery tasks are "content", their type and persist rule.

Every route and task is traced (``TRACE_SCOPE=all``). Registering one here gives
it a ``content_type`` (a label for filters and the Price Tracer) and a persist
rule:

* ``always``: save every run.
* ``content`` / ``llm``: save only when the work called an LLM, failed or queued
  a task. Unregistered routes use ``llm``.

Tasks queued from a traced request inherit nothing but their chain ids; give
them a type here by their registered ``task.name``.
"""

from __future__ import annotations

from app.observability.tracing import PERSIST_ALWAYS, PERSIST_CONTENT, PERSIST_LLM

DEFAULT_CONTENT_TYPE = "other"

# (METHOD, route template) -> (content_type, persist rule)
CONTENT_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    ("POST", "/api/v1/research"): ("research", PERSIST_ALWAYS),
    ("POST", "/api/v1/research/{session_id}/followup"): (
        "research_followup",
        PERSIST_ALWAYS,
    ),
}

# registered Celery task name -> (content_type, persist rule)
CONTENT_TASKS: dict[str, tuple[str, str]] = {
    "workers.tasks.search_source": ("source_search", PERSIST_ALWAYS),
    "workers.callbacks.process_results": ("ingestion", PERSIST_ALWAYS),
    "workers.tasks.refresh_research": ("research_refresh", PERSIST_CONTENT),
}

# Paths that are never traced (the viewer itself, health checks, API docs).
UNTRACED_PREFIXES = (
    "/api/v1/traces",
    "/api/v1/health",
    "/docs",
    "/redoc",
    "/openapi.json",
    "/favicon.ico",
)


def is_untraced_path(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in UNTRACED_PREFIXES)


def route_info(method: str, template: str) -> tuple[str, str, bool]:
    """``(content_type, persist, registered)`` for a route template."""
    found = CONTENT_ROUTES.get((method.upper(), template))
    if found is None:
        return DEFAULT_CONTENT_TYPE, PERSIST_LLM, False
    return found[0], found[1], True


def task_info(task_name: str) -> tuple[str, str, bool]:
    """``(content_type, persist, registered)`` for a Celery task name."""
    found = CONTENT_TASKS.get(task_name)
    if found is None:
        return "task", PERSIST_LLM, False
    return found[0], found[1], True
