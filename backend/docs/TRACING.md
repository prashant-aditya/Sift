# LLM tracing in Sift

Every API request and Celery task in Sift can be recorded as a **trace**: a tree
of steps (spans) with timings, inputs and outputs, every LLM call's prompt,
answer, tokens and cost, and a cost roll-up per step and model. You read traces
in **Traces-ui** (the Vite app in `Traces-ui/`), which also has the **Price
Tracer**, a dashboard of what the LLM calls cost.

The code lives in `app/observability/`. The design follows the shared
*LLM tracing blueprint* (`Traces-ui/LLM tracing blueprint.md`), so the trace
format is the same as the other services that use Traces-ui.

> **Development only.** Traces hold full prompts and user content. Tracing and
> the viewer routes are off unless `APP_ENV` (or `ENV`) is `development` or
> `dev`. No `TRACE_*` flag overrides that. In production nothing is recorded,
> and the viewer routes answer 404.

## 1. Turn it on

Add to `backend/.env` (all keys are in `.env.example`). `docker-compose.dev.yml`
already sets `APP_ENV`, so with Docker you only need the key. The example key
from `.env.example` is refused, because anyone can read it there.

```env
APP_ENV=development
TRACE_VIEWER_KEY=<a long random string>   # lets Traces-ui read traces
```

That is all you need. Start the API and worker as usual; traces appear in
`logs/` (relative to where the process runs). Both compose files mount
`backend/logs` into the API, worker and beat containers. They must share that
folder: the viewer runs in the API and reads only its own `logs/`, so without
the mount it would miss every background task. On Linux, create `backend/logs`
yourself first and make it writable for the container's user.

Settings are read from the environment (then `.env`) **every time they are
used**, so tests can flip them with `monkeypatch.setenv`.

| Setting | Default | What it does |
|---|---|---|
| `APP_ENV` | unset | Must be `development` or `dev`, or nothing is traced. |
| `TRACE_ENABLED` | `true` | Record traces (dev only). |
| `TRACE_VIEWER_ENABLED` | `true` | Serve the viewer routes (dev only). |
| `TRACE_VIEWER_KEY` | unset | Shared key; Traces-ui sends it as `Authorization: Bearer <key>`. |
| `TRACE_VIEWER_EMAILS` | unset | Comma-separated Supabase accounts allowed to sign in to Traces-ui. |
| `SUPABASE_JWT_SECRET` | unset | Verifies Supabase access tokens (HS256) for the email sign-in. |
| `TRACE_SCOPE` | `all` | `all` traces every route and task; `content` leaves out quick reads (section 2) and anything not registered (section 4.5). |
| `TRACE_CAPTURE_LEVEL` | `full` | `full` keeps inputs, outputs and prompts; `summary` keeps timings, tokens and cost only; `off` records nothing. |
| `TRACE_MAX_FIELD_CHARS` | `20000` | Longer strings are cut and end with `…[truncated N chars]`. |
| `TRACE_MAX_SPANS` | `500` | Spans past this are dropped (counted in `dropped_spans`). The cost roll-up still counts their LLM calls. |
| `TRACE_LOG_DIR` | `logs` | Where run folders and the index go. |
| `TRACE_KEEP_RUNS` | `200` | Run folders kept; older ones are deleted. Quick reads are not counted here. |
| `TRACE_KEEP_LIGHT_RUNS` | `50` | Quick reads kept, **per type** (section 2). |
| `TRACE_LOG_SPANS` | `true` | Log one line per finished span. |
| `TRACE_CONSOLE_TREE` | `false` | Print each finished trace as a tree in the console. |
| `LLM_PRICING_OVERRIDES` | unset | JSON, e.g. `{"gemini-2.5-flash": {"input": 0.3, "output": 2.5}}` (USD per 1M tokens). |

Even with tracing off, every response carries an `X-Trace-Id` header, an
incoming `X-Correlation-ID` is echoed back, and log lines are prefixed with the
call's trace id. Use these ids to match a log line to a trace.

## 2. Where traces go

```
logs/
├── sift_traces.jsonl                      # index: one row per saved run (Traces-ui reads this)
└── traces/
    └── 20261217T193645_research_f5f8b37d/ # <start time>_<content type>_<trace id 8>
        ├── _summary.txt                   # the step tree with timings and attributes
        ├── _llm_timing.txt                # one line per LLM call: model, tokens, cost
        ├── _trace.json                    # the whole trace (what Traces-ui shows)
        ├── 00-api_request.json            # one file per step, numbered in order;
        ├── 03-decompose_query.json        # nested steps are numbered parent.child
        └── 03.04-llm_call.json
```

`_summary.txt` is the quickest way to read a run without opening the UI:

```
POST /api/v1/research                                         [12.97s]  ok
  summary: depth=deep  cached=False  sub_queries=4  llm_calls=2  estimated_cost_usd=0.01313 …
├─ [1.30s] decompose_query
│  └─ [1.30s] llm_call role=decompose model=gemini-2.5-pro   input_tokens=125  output_tokens=15 …
├─ [6.96s] celery_chord                                       sources=4
├─ [4.53s] synthesize                                         answer_chars=2833
│  └─ [4.53s] llm_call role=synthesis model=gemini-2.5-pro   input_tokens=5059 output_tokens=650 …
```

**Every API route and every Celery task is saved.** There are two kinds of run:

- **Full runs**: research, follow-ups, anything that changes data, exports and
  every background task.
- **Quick reads**: page loads that only read data (sessions, notifications, the
  dashboard, the graph). Their folder name starts with `light-<type>`. They have
  a limit of their own, because the notification bell alone asks every minute
  and would push out your research runs. Traces-ui hides them until you tick
  *Show quick reads* or pick their type. A quick read that fails, calls an LLM or
  queues a task is kept as a full run.

Not traced: the viewer itself (`/api/v1/traces`), health checks and the API docs.

### What each run records

| What | How it shows |
|---|---|
| Pipeline and service steps | One step each: `decompose_query`, `search:<source>`, `extract_text`, `dedupe`, `chunk_text`, `embed`, `bm25_rank`, `dense_retrieve`, `synthesize`, `agent_reason`, `agent_tool:<name>`, `graph.*`, `export.*`, `analytics.*`, `proactive.*`, `trending.fetch`, `schedule.*`, `auth.verify_token` … |
| LLM calls | An `llm_call` step with prompt, answer, tokens, cost and every attempt |
| Outgoing HTTP calls | An `http <host>` step with method, path, query, status and size. Never headers or bodies; credentials in the query are redacted. |
| Database queries | Added up on the step that ran them: `db_queries`, `db_ms`, and the SQL of the first 20 in `db_statements` (the text, never the values) |
| Redis commands | Added up on the step: `redis_calls`, `redis_ms` |

The run summary has the totals (`db_queries`, `http_calls`, `redis_calls` and
their `_ms`). Times are added up, so they can exceed the run's own duration when
calls ran in parallel. The last three rows need no code: `io_autotrace.py` hooks
SQLAlchemy, httpx and redis.asyncio at startup, in development only.

Celery tasks are separate runs. They are linked to the request that queued them
by `origin_trace_id` and `parent_trace_id`, which travel in the task headers.
Traces-ui shows them inline under the step that queued them.

## 3. Read traces in Traces-ui

```bash
cd Traces-ui
npm install
npm run dev          # http://localhost:5174, proxies /svc/sift → http://localhost:8000
```

Sign in with the `TRACE_VIEWER_KEY`. If Supabase is configured (section 3.1),
you can sign in with an account instead. See `Traces-ui/README.md` for the
details.

The viewer API is at `/api/v1/traces` (it is never traced itself):

| Route | Returns |
|---|---|
| `GET /api/v1/traces` | index rows, newest first (`limit`, `content_type`, `status`, `parent_task_id`, `exclude_light`) |
| `GET /api/v1/traces/search?q=` | runs whose prompts, answers, inputs or outputs contain the text |
| `GET /api/v1/traces/costs` | the Price Tracer report (`from`, `to`, `bucket`, `content_type`, `provider`, `model`, `user_id`) |
| `GET /api/v1/traces/rate-card` | the prices in use and the date they were checked |
| `GET /api/v1/traces/me` | who you are signed in as |
| `GET /api/v1/traces/download` | a zip of recent runs, or of one run with `trace_id=` |
| `GET /api/v1/traces/{trace_id}` | one trace document (a prefix of at least 4 hex characters works) |
| `GET /api/v1/traces/{trace_id}/tree` | the `_summary.txt` text |
| `GET /api/v1/traces/{trace_id}/stages` | the run folder's numbered step files |

Responses: **404** when the viewer is off, **401** without a valid token,
**403** for a Supabase account that is not in `TRACE_VIEWER_EMAILS`.

```bash
curl -H "Authorization: Bearer $TRACE_VIEWER_KEY" http://localhost:8000/api/v1/traces?limit=5
```

### 3.1 Signing in with a Supabase account

Set `TRACE_VIEWER_EMAILS` and `SUPABASE_JWT_SECRET` in the backend, and
`VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY` in `Traces-ui/.env.local`.
Verification uses HS256 with the project's JWT secret. Projects that sign
tokens with asymmetric keys (newer Supabase projects can) are not accepted. Use
the viewer key there.

## 4. Adding tracing to new code

Import everything from `app.observability`. Each helper does nothing when no
trace is running (tests, production), so you never need an `if`.

### 4.1 A step: `@traced` or `span`

```python
from app.observability import traced, span, annotate

@traced("rerank", inputs=("query", "top_k"), output=False)
async def rerank(self, query: str, chunks: list[Chunk], top_k: int) -> list[Chunk]:
    ...
    annotate(kept=len(result))          # small facts shown on the step
    return result
```

- `inputs=` names the arguments to save. Leave out large objects, clients and
  anything holding credentials. `inputs=()` saves none.
- `output=False` skips saving the return value. Use it when the value is large
  (chunks, embeddings).
- `@traced` handles sync and async functions and async generators.

For a block inside a function, use `span`:

```python
with span("cache_lookup", query_hash=query_hash[:16]) as s:
    hit = await cache.get(key)
    s.annotate(hit=hit is not None)
```

Other helpers: `record_input(**fields)` and `record_output(**fields)` add to
the current step; `mark_skipped("reason")` marks a step that chose not to run;
`annotate_trace(**attrs)` sets run-level attributes (e.g. `query`,
`session_id`, `user_id`; the runs list shows them);
`set_summary(**facts)` adds headline facts to the run summary.

**Annotation code must never raise.** It runs in production too, as a no-op,
so `annotate(n=len(x))` on a field that can be `None` breaks the request. Guard
it.

### 4.2 An LLM call: `llm_call`

Calls through **google-genai** (`client.models.generate_content`,
`generate_content_stream` and the `client.aio` versions) are recorded
automatically, because the SDK is patched at startup in dev. Wrap them anyway,
so the call gets a role and its parameters:

```python
from app.observability import llm_call

with llm_call(provider="google", model=self._model, role="decompose",
              system=SYSTEM_PROMPT, prompt=query, temperature=0.1) as call:
    resp = await self._client.aio.models.generate_content(...)   # recorded as this call's attempt
```

Put the SDK call **directly** inside the block. A retry inside the block
becomes a second attempt of the same call.

**Raw HTTP calls are not patched.** The NVIDIA branch uses `httpx`. Wrap it in
`llm_call` and hand the response over, or there are no tokens and no cost:

```python
with llm_call(provider="nvidia", model=self._model, role="synthesis",
              messages=payload["messages"], temperature=t, max_tokens=n) as call:
    data = (await client.post(url, json=payload, headers=headers)).json()
    call.record_response(data)    # OpenAI-style body: reads usage, text, finish_reason, model
```

For a stream, collect the text and the final `usage` chunk, then call
`record_response` once at the end (see `Synthesizer._synthesize_via_nvidia`).
Or call `call.record_usage(input_tokens=…, output_tokens=…)` directly.

Use a short, stable `role` (`decompose`, `synthesis`, `context_summary`). The
Price Tracer groups calls by step, role and model.

### 4.3 Threads and work that outlives the request

`ThreadPoolExecutor.submit` (and so `loop.run_in_executor`) carries the trace
automatically. For a `threading.Thread` that is joined before the request ends:

```python
threading.Thread(target=with_context(work, arg)).start()
```

For work that outlives the request (fire-and-forget), give it its own run,
linked to the request by `origin_trace_id`:

```python
threading.Thread(target=bind_background(refresh, name="refresh_cache"), args=(key,)).start()
```

It takes a coroutine function too. Start it in a context of its own, or it
would join the request's trace:

```python
run = bind_background(update, name="knowledge_update", content_type="knowledge_update")
loop.create_task(run(session_id=sid), context=contextvars.Context())
```

### 4.4 Celery tasks

Nothing to do. The Celery signals in `celery_hooks.py` open a run for every
task and copy the queuing run's ids into the task headers. The step that queued
the task records it in `queued_tasks`.

### 4.5 Register a new endpoint or task

**Required:** `tests/test_observability/test_coverage.py` fails until every route
and task is in `app/observability/content_apis.py`. Give it a `content_type` (a
label for filters and the Price Tracer) and a save rule:

```python
("POST", "/api/v1/summaries"): ("summary", PERSIST_ALWAYS),   # in CONTENT_ROUTES
("GET", "/api/v1/summaries"): ("summary", PERSIST_LIGHT),     # only reads data
"workers.tasks.summarize": ("summary", PERSIST_ALWAYS),       # in CONTENT_TASKS
```

Use the route **template** (`/api/v1/research/{session_id}/followup`), not a
concrete path. If the new type should have a readable label in Traces-ui, add
it to `contentTypes` in `Traces-ui/src/config/services.ts`.

### 4.6 A new model

Add its price to `RATE_CARD` in `app/observability/pricing.py`, with the date you
checked it, or set `LLM_PRICING_OVERRIDES`. Unknown models are counted as $0
and flagged as **unpriced** in the trace and the Price Tracer.

## 5. "My call is not in the trace"

1. Is `APP_ENV` `development` or `dev` **in that process**? The Celery worker
   needs it too.
2. Is it a quick read (section 2)? Tick *Show quick reads* in Traces-ui. Older
   ones are deleted sooner, after `TRACE_KEEP_LIGHT_RUNS` of the same type.
   Is a **background task** missing? Then the containers don't share `logs/`
   (section 1).
3. Is the path untraced? `/api/v1/traces`, `/api/v1/health` and the API docs
   never are (`UNTRACED_PREFIXES`).
4. Is `TRACE_SCOPE=content` set? It leaves out quick reads.
5. Did the work run outside the request, in a plain `threading.Thread` or an
   `asyncio.create_task` started after the response? Use `with_context` or
   `bind_background`.
6. Is it an LLM behind a raw HTTP call (the NVIDIA branch)? It shows as a plain
   `http <host>` step with no tokens or cost until you wrap it in `llm_call` and
   call `record_response`.
7. Was the span limit hit? Check `dropped_spans` in the trace. The cost is
   still in `llm_usage`, but the steps are gone.
8. Is the cost $0? Either the model is missing from `pricing.py` (`priced:
   false`) or a stream never reported usage.
9. Is a prompt or answer cut? Long fields end with `…[truncated N chars]`.
   Raise `TRACE_MAX_FIELD_CHARS` if you need the whole text.
10. Was the server reloading? `uvicorn --reload` restarts on every save, and a
   run in flight is lost.

## 6. Tests

The autouse `_isolate_traces` fixture in `tests/conftest.py` turns tracing off,
ignores your `.env`, and points `TRACE_LOG_DIR` at a temporary folder, so the
suite never writes to `logs/`. Tracing tests live in
`tests/test_observability/`. To check a trace in a test, turn tracing on:

```python
from app.observability import trace_config

def test_rerank_is_traced(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    ...  # call the endpoint, then read trace_config.index_file()
```

`Traces-ui` has a contract test that checks a real trace against the types the
UI expects: `TRACE_FIXTURE=path/to/_trace.json npm test`.

## 7. Not covered

- Only local storage. There is no S3 sink; run folders stay on the machine that
  ran the work.
- NVIDIA calls are traced only where Sift wraps them in `llm_call` (the query
  analyser and synthesiser do). A new raw HTTP call needs the same wrapper.
- Embeddings are recorded as an `embed` step, with no tokens or cost.
- ChromaDB, DuckDuckGo (its own HTTP client) and Supabase's signing keys are
  timed as part of the step that uses them, not call by call.
- Celery's own Redis traffic (queueing, results) is not counted.
- What happens in the browser is not traced.
