"""Every route and Celery task Sift traces: its type and its save rule.

The ``content_type`` is the label Traces-ui and the Price Tracer filter by.
The save rule says which runs are kept:

* ``always``: every run. For research, anything that changes data, exports and
  every background task.
* ``light``: every run, as a **quick read** with a retention limit of its own
  (``TRACE_KEEP_LIGHT_RUNS`` per type) and hidden from the runs list until you
  ask for them. For plain reads: the notification bell alone asks every minute.
  A quick read that fails, calls an LLM or queues a task counts as a full run.
* ``content`` / ``llm``: only when the work called an LLM, failed or queued a
  task. Anything not listed here uses ``llm``.

``tests/test_observability/test_coverage.py`` fails when a route or task is
missing, so new ones can't be forgotten.
"""

from __future__ import annotations

from app.observability.tracing import (
    PERSIST_ALWAYS,
    PERSIST_LIGHT,
    PERSIST_LLM,
)

DEFAULT_CONTENT_TYPE = "other"

_V1 = "/api/v1"
_SESSION = f"{_V1}/sessions/{{session_id}}"
_SCHEDULE = f"{_V1}/schedules/{{schedule_id}}"
_SUGGESTION = f"{_V1}/suggestions/{{suggestion_id}}"

# (METHOD, route template) -> (content_type, save rule)
CONTENT_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    # Research
    ("POST", f"{_V1}/research"): ("research", PERSIST_ALWAYS),
    ("POST", f"{_V1}/research/{{session_id}}/followup"): (
        "research_followup",
        PERSIST_ALWAYS,
    ),
    ("POST", f"{_SUGGESTION}/execute"): ("research_suggestion", PERSIST_ALWAYS),
    # Suggestions
    ("GET", f"{_V1}/suggestions"): ("suggestions", PERSIST_LIGHT),
    ("POST", f"{_V1}/suggestions/refresh"): ("suggestions", PERSIST_ALWAYS),
    ("POST", f"{_SUGGESTION}/dismiss"): ("suggestions", PERSIST_ALWAYS),
    # Schedules
    ("GET", f"{_V1}/schedules"): ("schedules", PERSIST_LIGHT),
    ("POST", f"{_V1}/schedules"): ("schedules", PERSIST_ALWAYS),
    ("PATCH", _SCHEDULE): ("schedules", PERSIST_ALWAYS),
    ("DELETE", _SCHEDULE): ("schedules", PERSIST_ALWAYS),
    ("POST", f"{_SCHEDULE}/run"): ("schedules", PERSIST_ALWAYS),
    # Notifications
    ("GET", f"{_V1}/notifications"): ("notifications", PERSIST_LIGHT),
    ("PATCH", f"{_V1}/notifications/{{notification_id}}/read"): (
        "notifications",
        PERSIST_LIGHT,
    ),
    ("POST", f"{_V1}/notifications/read-all"): ("notifications", PERSIST_LIGHT),
    # Sessions
    ("GET", f"{_V1}/sessions"): ("sessions", PERSIST_LIGHT),
    ("GET", _SESSION): ("sessions", PERSIST_LIGHT),
    ("PATCH", _SESSION): ("sessions", PERSIST_ALWAYS),
    ("DELETE", _SESSION): ("sessions", PERSIST_ALWAYS),
    ("GET", f"{_SESSION}/turns/{{turn_id}}/trace"): ("sessions", PERSIST_LIGHT),
    # Sharing
    ("POST", f"{_SESSION}/share"): ("sharing", PERSIST_ALWAYS),
    ("DELETE", f"{_SESSION}/share"): ("sharing", PERSIST_ALWAYS),
    ("GET", f"{_SESSION}/collaborators"): ("sharing", PERSIST_LIGHT),
    ("DELETE", f"{_SESSION}/collaborators/{{collaborator_id}}"): (
        "sharing",
        PERSIST_ALWAYS,
    ),
    # Knowledge graph
    ("GET", f"{_V1}/knowledge"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_V1}/knowledge/search"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_V1}/knowledge/graph"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_V1}/knowledge/entities/{{name}}"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_V1}/knowledge/connections"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_SESSION}/graph"): ("knowledge", PERSIST_LIGHT),
    ("GET", f"{_V1}/knowledge/recall"): ("knowledge_recall", PERSIST_ALWAYS),
    # Export
    ("GET", f"{_SESSION}/export"): ("export", PERSIST_ALWAYS),
    ("GET", f"{_V1}/knowledge/export"): ("export", PERSIST_ALWAYS),
    # Dashboard and source list
    ("GET", f"{_V1}/analytics"): ("analytics", PERSIST_LIGHT),
    ("GET", f"{_V1}/sources"): ("sources", PERSIST_LIGHT),
}

# registered Celery task name -> (content_type, save rule)
CONTENT_TASKS: dict[str, tuple[str, str]] = {
    "workers.tasks.search_source": ("source_search", PERSIST_ALWAYS),
    "workers.callbacks.process_results": ("ingestion", PERSIST_ALWAYS),
    "workers.tasks.refresh_research": ("research_refresh", PERSIST_ALWAYS),
    "workers.tasks.extract_knowledge": ("knowledge_update", PERSIST_ALWAYS),
    "workers.agents.run_specialist": ("agent_specialist", PERSIST_ALWAYS),
    # The daily beat job queues one run_schedule per schedule that is due.
    "workers.scheduled.run_scheduled_research": ("scheduled_research", PERSIST_ALWAYS),
    "workers.scheduled.run_schedule": ("scheduled_research", PERSIST_ALWAYS),
    # The weekly beat job queues one analysis per active user.
    "workers.scheduled.analyze_knowledge_gaps": ("proactive_analysis", PERSIST_ALWAYS),
    "workers.scheduled.analyze_user_knowledge": ("proactive_analysis", PERSIST_ALWAYS),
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


def in_scope(persist: str, registered: bool, scope: str) -> bool:
    """``TRACE_SCOPE=content`` leaves out quick reads and unregistered work."""
    return scope != "content" or (registered and persist != PERSIST_LIGHT)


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
