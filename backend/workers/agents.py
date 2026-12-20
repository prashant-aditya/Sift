"""Specialist research agents as Celery tasks (Sprint 12, CP-4.4.4).

The coordinator in the API queues one ``run_specialist`` per specialist on
the ``agents`` queue and listens on the run's Redis channel. The task
reports ``started``, then each step as it happens, then ``done`` with the
agent's findings and evidence (``app/agents/events.py``). The task itself
never waits on other tasks: sources are searched in this process.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional
from uuid import UUID

from app.agents.events import Publisher
from app.agents.specialists import SpecialistRequest, specialist_for
from app.agents.state import AgentEvent
from app.config import get_settings
from app.db.session import create_engine, create_sessionmaker
from workers.celery_app import celery_app

logger = logging.getLogger(__name__)

_TIMEOUT_S = float(get_settings().agent_specialist_timeout_s)

#: One embedding model per worker process, shared by its tasks.
_embedder: Optional[Any] = None


def _shared_embedder() -> Any:
    global _embedder
    if _embedder is None:
        from app.core.factory import build_embedder

        _embedder = build_embedder()
    return _embedder


async def run_specialist_async(
    run_id: str,
    agent_type: str,
    request_data: dict[str, Any],
    *,
    publisher: Any = None,
    make_deps: Any = None,
) -> dict[str, Any]:
    """Run one specialist and report it on the run's channel."""
    settings = get_settings()
    pub = publisher or Publisher(settings.redis_url, run_id)
    await pub.send({"kind": "started", "agent": agent_type})

    async def emit(event: AgentEvent) -> None:
        await pub.send(
            {
                "kind": "event",
                "agent": agent_type,
                "event": event.model_dump(mode="json"),
            }
        )

    engine = None
    try:
        request = SpecialistRequest.model_validate(request_data)
        user_id = UUID(request.user_id) if request.user_id else None
        if make_deps is not None:
            deps = make_deps(user_id)
        else:
            from app.core.factory import build_orchestrator

            engine = create_engine(settings)
            orchestrator = build_orchestrator(
                db_sessionmaker=create_sessionmaker(engine),
                embedder=_shared_embedder(),
            )
            deps = orchestrator.agent_deps(user_id)
        outcome = await specialist_for(agent_type).run(request, deps, emit)
        message: dict[str, Any] = {
            "kind": "done",
            "agent": agent_type,
            "outcome": outcome.to_json(),
        }
        summary = {
            "agent": agent_type,
            "confidence": outcome.findings.confidence,
            "steps": len(outcome.steps),
            "passages": len(outcome.chunks),
        }
    except Exception as exc:
        logger.exception("Specialist %s failed (run %s)", agent_type, run_id)
        message = {
            "kind": "done",
            "agent": agent_type,
            "error": f"failed ({type(exc).__name__})",
        }
        summary = {"agent": agent_type, "error": message["error"]}
    finally:
        if engine is not None:
            await engine.dispose()
    await pub.send(message)
    if publisher is None:
        await pub.close()
    return summary


@celery_app.task(
    name="workers.agents.run_specialist",
    soft_time_limit=_TIMEOUT_S + 10,
    time_limit=_TIMEOUT_S + 20,
    # Nobody listens for a re-run after a crash: don't redeliver.
    acks_late=False,
    ignore_result=True,
)
def run_specialist(
    *, run_id: str, agent_type: str, request: dict[str, Any]
) -> dict[str, Any]:
    return asyncio.run(run_specialist_async(run_id, agent_type, request))
