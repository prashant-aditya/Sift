# Sift: backend

The API behind Sift, a self-hosted research engine. It splits a question into parts, searches several sources at once, writes an answer with numbered citations, and builds a knowledge graph from what it finds.

Built with FastAPI, Celery, Redis, ChromaDB and PostgreSQL (SQLite in development). The web app is on the [`frontend`](https://github.com/prashant-aditya/Sift/tree/frontend) branch.

## How it works

```
 Web app ── POST /api/v1/research ──▶ FastAPI ──▶ which depth?
                                                      │
              ┌───────────────────────────────────────┤
       quick / standard                             deep
              ▼                                       ▼
     Answer in the cache?                    Coordinator agent
       │ yes        │ no                     plans the research
       │            ▼                                 │
       │   1. split the question                      ▼
       │   2. search all sources             Searches alone, or with the
       │      in parallel                    Academic and/or Practitioner
       │   3. clean, chunk, embed            agents (both: + Fact-check)
       │            │                                 │
       │            └────────────────┬────────────────┘
       │                             ▼
       │            Pick the best passages (BM25 + vectors)
       │                             ▼
       │            LLM writes the answer with citations
       │                             │
       └──────────────┬──────────────┘
                      ▼
       Stream to the browser, live (SSE)
                      ▼
       Signed in? Save the session, then add
       its topics to the knowledge graph
```

| Part | Job |
|---|---|
| Celery workers | Searches, agents and scheduled research |
| Redis | Job queue, cache, rate limits |
| ChromaDB | Passages and their embeddings |
| PostgreSQL / SQLite | Users, sessions, knowledge graph |
| Gemini, with an NVIDIA fallback | Splits questions, writes answers |

**Sources:** DuckDuckGo, Wikipedia, Hacker News, arXiv, Stack Overflow, and Reddit (needs API keys).

## Quick start

You need Docker and a free [Gemini API key](https://aistudio.google.com/apikey).

```bash
git clone -b backend https://github.com/prashant-aditya/Sift.git
cd Sift/backend
cp .env.example .env
```

In `.env`, set `GOOGLE_API_KEY` and clear the placeholder keys you don't use. Then:

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build -d
docker exec sift-backend-dev alembic upgrade head    # creates the database tables
curl http://localhost:8000/api/v1/health
```

Every endpoint is listed at http://localhost:8000/docs, where you can also try them.

## Settings

The main ones; more are explained in [`.env.example`](backend/.env.example).

| Variable | What it's for |
|---|---|
| `GOOGLE_API_KEY` | The main model (Gemini) |
| `NVIDIA_API_KEY` | Optional: the fallback when Gemini fails |
| `SUPABASE_URL` | Sign-in (older Supabase projects need `SUPABASE_JWT_SECRET` instead). Without it, research works but nothing is saved |
| `DATABASE_URL` | Defaults to a local SQLite file. In production, use PostgreSQL (`postgresql+asyncpg://...`) so all containers share one database |
| `FRONTEND_URL` | The web app's address, allowed to call this API |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | Turn on Reddit |

## Commands

Run these in `backend/`:

| Command | What it does |
|---|---|
| `make dev` | Start with hot reload |
| `make test` | Run the tests |
| `make lint` | Lint and format check |
| `make logs` | Follow the logs |
| `make down` | Stop everything |

## Folders

```
backend/
  app/api/          endpoints
  app/core/         research pipeline and model calls
  app/agents/       Deep research agents
  app/sources/      search adapters
  app/ingestion/    clean, chunk, embed
  app/retrieval/    passage ranking
  app/knowledge/    knowledge graph
  workers/          Celery tasks and schedules
  plugins/          extra sources
  migrations/       database changes
  tests/
  docs/
```

## More

- [Quick start guide](QUICKSTART.md) and [demo queries](demo_queries.md)
- [Agent architecture](backend/docs/agent-architecture.md) and [adding agent tools](backend/docs/adding-agent-tools.md)
- [Adding a source](backend/docs/custom-source-plugins.md)
- [Tracing](backend/docs/TRACING.md)
- [Specification](backend/docs/SPECIFICATION.md): the original design in detail
- [Roadmap](backend/docs/ROADMAP.md): the sprint-by-sprint plan and what's done
