# Traces-ui

A viewer for Sift's LLM traces. It shows what each research request did, step by
step, with every prompt, answer, token count and cost. The **Price Tracer**
dashboard shows what the LLM calls cost over time, by model, step and endpoint.

It reads the trace API that the Sift backend serves in development
(`/api/v1/traces`). The backend side, including how to turn tracing on and how
to trace new code, is documented in `Sift backend/Sift/backend/docs/TRACING.md`.

Built with React 19, TypeScript and Vite. The charts are hand-written SVG; there
is no chart library.

## Quick start

You need Node 22.12 or newer and a Sift backend running with tracing on:

```env
# Sift backend/Sift/backend/.env
APP_ENV=development
TRACE_VIEWER_KEY=<a long random string>
```

Then:

```bash
cd Traces-ui
npm install
npm run dev
```

Open http://localhost:5174 and sign in with the `TRACE_VIEWER_KEY` value.

The dev server proxies `/svc/sift/*` to the backend (`http://localhost:8000` by
default) and removes the `Origin` header, so the backend needs no CORS change.

## Settings

Copy `.env.example` to `.env` (gitignored) and change what you need:

| Variable | Default | What it does |
|---|---|---|
| `SIFT_UPSTREAM` | `http://localhost:8000` | Where the dev and preview servers send `/svc/sift/*`. |
| `VITE_SIFT_API_BASE` | `/svc/sift` | Call the backend directly instead (a hosted build). The backend's CORS must then allow this origin. |
| `VITE_SUPABASE_URL`, `VITE_SUPABASE_ANON_KEY` | unset | Turn on "Sign in with a Sift account". Same values as the Sift frontend's `NEXT_PUBLIC_SUPABASE_*`. |

## Signing in

- **Viewer key.** Paste the backend's `TRACE_VIEWER_KEY`. This always works.
- **Sift account.** Email and password through Supabase. Only offered when the
  `VITE_SUPABASE_*` values are set. The backend also needs `SUPABASE_JWT_SECRET`,
  and the email must be in `TRACE_VIEWER_EMAILS`. Otherwise the sign-in fails
  with "This account is not a traces viewer".

The token is kept in `sessionStorage`, so it is gone when you close the tab. An
expired Supabase token sends you back to the sign-in screen.

## Screens

| Screen | Address | What it shows |
|---|---|---|
| Runs | `#/sift/traces` | Saved runs, newest first. Quick reads (page loads that only read data) are hidden until you tick *Show quick reads* or pick their type. Filter by text, type and status; search inside prompts and answers; group a request with the Celery tasks it queued; tick two runs to compare; download a zip. |
| Trace | `#/sift/traces/<id>` | Insights (root cause, retries, unpriced calls, slow steps), the step waterfall, the selected step's inputs, outputs and errors, every LLM call with its messages and attempts, and the cost roll-up. Queued task runs can be shown inline. |
| Compare | `#/sift/traces/<id>?compare=<other id>` | Two runs side by side: totals with differences, LLM calls matched by step and role (with both prompts and answers), and step timings. |
| Price Tracer | `#/sift/price` | KPIs, cost over time stacked by model, cost by model and by step, a step × model heatmap, cost by endpoint, step settings, the most expensive runs, and the rate card. |

Every filter is in the address, so a link opens the same view. Trace ids can be
shortened to their first 8 characters.

The theme follows the system until you pick one with the button in the top bar
(system, light, dark).

## Scripts

```bash
npm run dev         # dev server on :5174
npm run build       # typecheck, then build to dist/
npm run preview     # serve dist/ on :4174 (with the same proxy)
npm run typecheck   # tsc -b
npm run lint        # oxlint
npm test            # vitest
```

### Contract test

`src/test/contract.test.ts` checks a real trace document, index rows and cost
report against the types the UI relies on. By default it uses the fixtures in
`src/test/fixtures/`, which were made from a real Sift run. To check a trace
from your own backend:

```bash
TRACE_FIXTURE="../Sift backend/Sift/backend/logs/traces/<run folder>/_trace.json" npm test
```

Run it after changing the trace format on the backend.

## Layout

```
src/
├── api/        types.ts (the trace contract), client.ts (fetch, errors, timeouts)
├── auth/       sign-in screen, session storage, Supabase password sign-in
├── config/     services.ts: everything specific to Sift
├── components/ shared UI pieces (badges, chips, notices, icons)
├── lib/        formatting, hash router, hooks
├── traces/     runs list, trace view, waterfall, LLM call panel, compare, insights
├── price/      Price Tracer page, chart components, chart data helpers
└── test/       fixtures, builders, contract and render tests
```

The logic that matters (span trees, insights, filters, comparison, task
linking, chart data) is in plain `.ts` modules with unit tests next to them.
The `.tsx` files only render.

## Adding another backend

The UI is written for more than one backend. Sift is the only one today. To
add one that serves the same trace API:

1. Add its id to `ServiceId` and write its `ServiceConfig` in
   `src/config/services.ts`: API base and prefix, content type labels, how to
   title a run, chips, top-run columns, and Supabase settings.
2. Add it to `SERVICES` in the same file.
3. Add a proxy entry to `UPSTREAMS` in `vite.config.ts`
   (`/svc/<id>` → `<ID>_UPSTREAM`), and the variable to `.env.example`.
4. Run the contract test against one of its traces (`TRACE_FIXTURE=…`).

## Troubleshooting

| You see | Likely cause |
|---|---|
| "The trace viewer is off on this backend" | The backend is not running with `APP_ENV=development` (it answers 404). |
| "Cannot reach Sift" | The backend is not running, or `SIFT_UPSTREAM` points to the wrong port. |
| Sent back to the sign-in screen | The key changed on the backend, or a Supabase token expired. |
| "…not a traces viewer" | The email is not in the backend's `TRACE_VIEWER_EMAILS`. |
| A run is missing | It may be a quick read (tick *Show quick reads*), or old enough to be deleted. See `TRACING.md`, section 5. |
| Background tasks are missing | The backend and worker containers must share one `logs` folder. See `TRACING.md`, section 1. |
| `$0` and an "unpriced" warning | The model is missing from the backend's rate card (`pricing.py`). |
