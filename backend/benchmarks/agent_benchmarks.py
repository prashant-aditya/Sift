"""Agent performance benchmarks (CP-4.8.3).

Targets from the Phase 4 plan:

* single-agent simple query: under 10 s
* multi-agent complex query: under 30 s
* proactive analysis for 100 entities: under 60 s

``live`` runs Deep research against a running API, exactly as the app does
(real sources, real model), and breaks each run down by phase: model calls,
source searches, agent steps, first answer token. ``proactive`` seeds a
throwaway SQLite database with 100 entities and times one analysis (no
network). ``all`` does both.

Examples (from ``backend/``)::

    python -m benchmarks.agent_benchmarks proactive
    python -m benchmarks.agent_benchmarks live --api http://localhost:8000 \\
        --token-file /path/to/token --runs 3 --json results.json

``--token-file`` holds a bearer token for a signed-in user (runs are saved
to that account, then archived unless ``--keep``). Exit status is 0 unless
``--strict`` is given and a median misses its target.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

TARGETS_S = {"simple": 10.0, "complex": 30.0, "proactive": 60.0}

SIMPLE = [
    "What is a Bloom filter?",
    "What does a write-ahead log do in a database?",
    "What is consistent hashing?",
    "What is a B-tree index?",
    "What is copy-on-write?",
]
COMPLEX = [
    "Compare Raft vs Paxos for leader election in practice",
    "Kafka vs RabbitMQ for event streaming: which is better?",
    "Compare PostgreSQL MVCC and MySQL InnoDB for concurrent writes",
    "gRPC vs REST for internal microservice APIs: trade-offs in practice",
    "Compare LSM trees and B-trees for write-heavy workloads",
]


# --- live runs ----------------------------------------------------------------


@dataclass
class Run:
    kind: str
    query: str
    total_s: float = 0.0
    first_agent_event_s: Optional[float] = None
    first_token_s: Optional[float] = None
    server_latency_ms: Optional[int] = None
    mode: Optional[str] = None
    agents: list[str] = field(default_factory=list)
    iterations: Optional[int] = None
    confidence: Optional[float] = None
    #: (agent, action, duration_ms) for every finished step.
    steps: list[tuple[str, str, int]] = field(default_factory=list)
    #: source -> latency_ms (searches that answered) or error text.
    sources: dict[str, Any] = field(default_factory=dict)
    session_id: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.server_latency_ms is not None


async def _stream_run(
    client: Any, api: str, token: str, kind: str, query: str, sources: list[str]
) -> Run:
    run = Run(kind=kind, query=query)
    body: dict[str, Any] = {"query": query, "depth": "deep"}
    if sources:
        body["sources"] = sources
    started = time.perf_counter()
    event = None
    try:
        async with client.stream(
            "POST",
            f"{api}/api/v1/research",
            json=body,
            headers={"Authorization": f"Bearer {token}"},
            timeout=300,
        ) as res:
            if res.status_code != 200:
                run.error = f"HTTP {res.status_code}"
                return run
            async for line in res.aiter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                    continue
                if not line.startswith("data:") or event is None:
                    continue
                data = json.loads(line[5:])
                now = time.perf_counter() - started
                if event.startswith("agent_") and run.first_agent_event_s is None:
                    run.first_agent_event_s = now
                if event == "token" and run.first_token_s is None:
                    run.first_token_s = now
                if event == "agent_action_complete":
                    run.steps.append(
                        (
                            str(data.get("agent")),
                            str(data.get("action")),
                            int(data.get("duration_ms") or 0),
                        )
                    )
                elif event == "source_complete":
                    run.sources[data["source"]] = data.get("latency_ms")
                elif event == "source_error":
                    run.sources[data["source"]] = f"error: {data.get('error')}"
                elif event == "status" and data.get("session_id"):
                    run.session_id = data["session_id"]
                elif event == "error":
                    run.error = data.get("code") or data.get("message") or "error"
                    run.session_id = data.get("session_id") or run.session_id
                elif event == "complete":
                    run.server_latency_ms = data.get("latency_ms")
                    run.session_id = data.get("session_id") or run.session_id
                    agent = data.get("agent") or {}
                    run.mode = agent.get("mode")
                    run.agents = list(agent.get("agents") or [])
                    run.iterations = agent.get("iterations")
                    run.confidence = agent.get("confidence")
    except Exception as exc:  # network trouble is a result, not a crash
        run.error = f"{type(exc).__name__}: {exc}"
    run.total_s = round(time.perf_counter() - started, 2)
    return run


async def live(
    api: str,
    token: str,
    *,
    runs: int,
    sources: list[str],
    pause_s: float,
    keep: bool,
) -> list[Run]:
    import httpx

    results: list[Run] = []
    async with httpx.AsyncClient() as client:
        for kind, questions in (("simple", SIMPLE), ("complex", COMPLEX)):
            for i in range(runs):
                query = questions[i % len(questions)]
                run = await _stream_run(client, api, token, kind, query, sources)
                results.append(run)
                _print_run(run)
                if pause_s:
                    # Free model tiers limit requests per minute.
                    await asyncio.sleep(pause_s)
        if not keep:
            for run in results:
                if run.session_id:
                    await client.delete(
                        f"{api}/api/v1/sessions/{run.session_id}",
                        headers={"Authorization": f"Bearer {token}"},
                    )
    return results


def _print_run(run: Run) -> None:
    if run.error:
        print(f"  {run.kind:8} {run.total_s:6.1f}s  FAILED ({run.error})  {run.query}")
        return
    first = f"{run.first_token_s:.1f}s" if run.first_token_s is not None else "-"
    print(
        f"  {run.kind:8} {run.total_s:6.1f}s  first token {first:>6}  "
        f"{run.mode or '?':6} {len(run.agents)} agent(s) "
        f"{run.iterations} it.  {run.query}"
    )


def _phase_breakdown(runs: list[Run]) -> dict[str, Any]:
    """Median time per kind of step, and per source, across *runs*."""
    by_action: dict[str, list[int]] = {}
    by_source: dict[str, list[int]] = {}
    for run in runs:
        for _agent, action, ms in run.steps:
            by_action.setdefault(action, []).append(ms)
        for source, latency in run.sources.items():
            if isinstance(latency, int):
                by_source.setdefault(source, []).append(latency)
    return {
        "step_median_ms": {k: int(statistics.median(v)) for k, v in by_action.items()},
        "source_median_ms": {
            k: int(statistics.median(v)) for k, v in sorted(by_source.items())
        },
    }


def summarize_live(results: list[Run]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for kind in ("simple", "complex"):
        runs = [r for r in results if r.kind == kind]
        ok = [r for r in runs if r.ok]
        totals = [r.total_s for r in ok]
        firsts = [r.first_token_s for r in ok if r.first_token_s is not None]
        median = round(statistics.median(totals), 2) if totals else None
        summary[kind] = {
            "runs": len(runs),
            "failed": len(runs) - len(ok),
            "median_s": median,
            "min_s": min(totals) if totals else None,
            "max_s": max(totals) if totals else None,
            "median_first_token_s": (
                round(statistics.median(firsts), 2) if firsts else None
            ),
            "target_s": TARGETS_S[kind],
            "met": median is not None and median < TARGETS_S[kind],
            "modes": sorted({r.mode for r in ok if r.mode}),
            **_phase_breakdown(ok),
        }
    return summary


# --- proactive analysis -------------------------------------------------------


async def proactive(entities: int = 100) -> dict[str, Any]:
    """Seed *entities* entities with sessions and links, then time one
    analysis (trending items are given, so no network is used)."""
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.agents.proactive import ProactiveResearchAgent, analyze_user
    from app.agents.trending import TrendingItem
    from app.db.models import (
        Base,
        KnowledgeEntity,
        KnowledgeEntitySession,
        KnowledgeRelationship,
        ResearchSession,
        User,
    )
    from app.db.session import create_sessionmaker

    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory() as tmp:
        engine = create_async_engine(f"sqlite+aiosqlite:///{Path(tmp) / 'bench.db'}")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sm = create_sessionmaker(engine)
        user = uuid.uuid4()
        names = [f"tool {i}" for i in range(entities)]
        ids = {n: uuid.uuid4() for n in names}
        sessions = [uuid.uuid4() for _ in range(max(4, entities // 8))]
        async with sm() as db:
            db.add(User(id=user, external_id="benchmark"))
            for s in sessions:
                db.add(ResearchSession(id=s, user_id=user, updated_at=now))
            for i, name in enumerate(names):
                seen = now - timedelta(days=i % 60)
                db.add(
                    KnowledgeEntity(
                        id=ids[name],
                        user_id=user,
                        name=name,
                        type="technology" if i % 3 else "concept",
                        aliases=[],
                        mention_count=2 + i % 5,
                        first_seen=seen,
                        last_seen=seen,
                    )
                )
            await db.flush()
            for i, name in enumerate(names):
                other = names[(i * 7) % entities]
                session = sessions[i % len(sessions)]
                if other != name:
                    db.add(
                        KnowledgeRelationship(
                            id=uuid.uuid4(),
                            user_id=user,
                            source_entity_id=ids[name],
                            target_entity_id=ids[other],
                            type="alternative_to" if i % 4 == 0 else "depends_on",
                            session_id=session,
                        )
                    )
                db.add(KnowledgeEntitySession(entity_id=ids[name], session_id=session))
            await db.commit()

        items = [
            TrendingItem(f"{names[i]} released", f"https://t.example/{i}", "HN", i)
            for i in range(0, entities, 2)
        ]

        async def fetch() -> list[TrendingItem]:
            return items

        agent = ProactiveResearchAgent(now=now, trending_fetcher=fetch)
        started = time.perf_counter()
        result = await analyze_user(sm, user, notify=True, agent=agent)
        elapsed = time.perf_counter() - started
        await engine.dispose()
    return {
        "entities": result.get("entities"),
        "new_suggestions": result.get("new"),
        "seconds": round(elapsed, 3),
        "target_s": TARGETS_S["proactive"],
        "met": elapsed < TARGETS_S["proactive"],
    }


# --- command line -------------------------------------------------------------


def _parse(argv: Optional[list[str]]) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("mode", choices=["live", "proactive", "all"])
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--token-file", help="file holding a bearer token")
    p.add_argument("--runs", type=int, default=3, help="runs per kind (live)")
    p.add_argument(
        "--sources",
        default="",
        help="comma-separated sources (default: the server's default set)",
    )
    p.add_argument("--pause", type=float, default=5.0, help="seconds between runs")
    p.add_argument("--keep", action="store_true", help="keep the sessions created")
    p.add_argument("--entities", type=int, default=100)
    p.add_argument("--json", help="write the results to this file")
    p.add_argument("--strict", action="store_true", help="exit 1 if a target is missed")
    return p.parse_args(argv)


async def _main(args: argparse.Namespace) -> int:
    report: dict[str, Any] = {"at": datetime.now(timezone.utc).isoformat()}
    missed = False
    if args.mode in ("proactive", "all"):
        print(f"Proactive analysis, {args.entities} entities:")
        report["proactive"] = await proactive(args.entities)
        print(f"  {json.dumps(report['proactive'])}")
        missed |= not report["proactive"]["met"]
    if args.mode in ("live", "all"):
        if not args.token_file:
            print("live mode needs --token-file", file=sys.stderr)
            return 2
        token = Path(args.token_file).read_text().strip()
        sources = [s for s in args.sources.split(",") if s.strip()]
        print(f"Live Deep research against {args.api}, {args.runs} run(s) each:")
        results = await live(
            args.api,
            token,
            runs=args.runs,
            sources=sources,
            pause_s=args.pause,
            keep=args.keep,
        )
        report["live"] = summarize_live(results)
        report["runs"] = [asdict(r) for r in results]
        for kind, s in report["live"].items():
            verdict = "met" if s["met"] else "NOT met"
            print(
                f"{kind}: median {s['median_s']}s (target <{s['target_s']}s, "
                f"{verdict}); first token {s['median_first_token_s']}s; "
                f"failed {s['failed']}/{s['runs']}"
            )
            print(f"  steps (median ms): {s['step_median_ms']}")
            print(f"  sources (median ms): {s['source_median_ms']}")
            missed |= not s["met"]
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2, default=str))
    return 1 if (args.strict and missed) else 0


def main(argv: Optional[list[str]] = None) -> int:
    return asyncio.run(_main(_parse(argv)))


if __name__ == "__main__":
    sys.exit(main())
