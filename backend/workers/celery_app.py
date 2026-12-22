"""Celery application configuration for Sift workers."""

from __future__ import annotations

import os

from celery import Celery
from celery.schedules import crontab

from app.observability import install as install_observability
from app.observability.celery_hooks import install as install_task_tracing
from workers.result_backend import with_polling


def _env(name: str, default: str) -> str:
    val = os.getenv(name)
    return val if val is not None and val != "" else default


def _redis_url_fallback(default: str) -> str:
    """
    Prefer explicit Celery URLs, but fall back to UPSTASH_REDIS_URL for
    free-tier deployments where a single Redis URL is provided.
    """
    return _env("UPSTASH_REDIS_URL", default)


_result_backend = _env(
    "CELERY_RESULT_BACKEND", _redis_url_fallback("redis://redis:6379/0")
)

celery_app = Celery(
    "sift",
    broker=_env("CELERY_BROKER_URL", _redis_url_fallback("redis://redis:6379/0")),
    backend=_result_backend,
    include=[
        "workers.tasks",
        "workers.callbacks",
        "workers.scheduled",
        "workers.agents",
    ],
)

# Set here, not in the constructor: Celery prefers the CELERY_RESULT_BACKEND
# variable to what the constructor is given.
celery_app.backend_cls = with_polling(_result_backend)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    enable_utc=True,
    timezone="UTC",
    task_soft_time_limit=15,
    task_time_limit=20,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    # Celery's own default is one process per CPU core. Each process loads the
    # embedding model (up to about 0.7 GB), so a many-core PC ran out of memory.
    worker_concurrency=int(_env("WORKER_CONCURRENCY", "4")),
    task_routes={
        "workers.tasks.search_source": {"queue": "search"},
        "workers.callbacks.process_results": {"queue": "ingestion"},
        "workers.tasks.refresh_research": {"queue": "ingestion"},
        "workers.tasks.extract_knowledge": {"queue": "ingestion"},
        # Long jobs get their own queue so they never hold up a live search.
        "workers.scheduled.*": {"queue": "background"},
        # Specialist research agents (Deep research with several agents).
        "workers.agents.*": {"queue": "agents"},
    },
    # Celery Beat (the `beat` compose service).
    beat_schedule={
        "scheduled-research-daily": {
            "task": "workers.scheduled.run_scheduled_research",
            "schedule": crontab(hour=7, minute=0),
        },
        # Proactive suggestions (CP-4.6.4): Mondays 06:00 UTC.
        "proactive-analysis-weekly": {
            "task": "workers.scheduled.analyze_knowledge_gaps",
            "schedule": crontab(hour=6, minute=0, day_of_week=1),
        },
    },
)

# One trace per task, linked to the request that queued it (dev only), and
# [<trace_id>] in worker log lines.
install_task_tracing()
install_observability()
