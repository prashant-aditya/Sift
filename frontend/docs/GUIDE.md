# Sift frontend guide

The web app for Sift, a self-hosted research engine. You ask a question; Sift searches several sources at once, streams back an answer with numbered citations, saves the session and adds what it learned to your personal knowledge graph.

Built with Next.js 16 (App Router), React 19, Tailwind CSS 4, Base UI with shadcn components, d3 for the graph and Recharts for the dashboard. It talks to the FastAPI backend (the `backend` branch of this repository) over REST and Server-Sent Events (SSE).

| | Dark | Light |
|---|---|---|
| Landing | ![Landing, dark](screenshots/01-landing-dark.png) | ![Landing, light](screenshots/01-landing-light.png) |
| Answer streaming | ![Research streaming, dark](screenshots/02-research-streaming-dark.png) | ![Research streaming, light](screenshots/02-research-streaming-light.png) |
| Answer with evidence | ![Research complete, dark](screenshots/03-research-complete-dark.png) | ![Research complete, light](screenshots/03-research-complete-light.png) |
| Agent reasoning (Deep) | ![Agent reasoning, dark](screenshots/04-agent-reasoning-dark.png) | ![Agent reasoning, light](screenshots/04-agent-reasoning-light.png) |
| Knowledge graph | ![Knowledge graph, dark](screenshots/05-knowledge-graph-dark.png) | ![Knowledge graph, light](screenshots/05-knowledge-graph-light.png) |
| Entity detail | ![Entity detail, dark](screenshots/06-entity-detail-dark.png) | ![Entity detail, light](screenshots/06-entity-detail-light.png) |
| Dashboard | ![Dashboard, dark](screenshots/07-dashboard-dark.png) | ![Dashboard, light](screenshots/07-dashboard-light.png) |
| Library and session sidebar | ![Library and session sidebar, dark](screenshots/08-session-sidebar-dark.png) | ![Library and session sidebar, light](screenshots/08-session-sidebar-light.png) |
| Sign in | ![Sign in, dark](screenshots/09-sign-in-dark.png) | ![Sign in, light](screenshots/09-sign-in-light.png) |

The library shots come from a real backend's test account; the rest use the built-in mock data (see [Mock mode](#mock-mode)). All are taken by `e2e/screenshots.spec.ts`.

## Contents

- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Scripts](#scripts)
- [Deploying](#deploying)
- [Architecture](#architecture)
- [API contract](#api-contract)
- [Design system](#design-system)
- [Testing](#testing)
- [Accessibility](#accessibility)
- [Performance](#performance)

## Quick start

You need Node.js 20 and npm.

```bash
cd frontend
npm ci
```

### Mock mode

No backend needed: every page runs on built-in sample data, including a streamed answer, a Deep research run with agent steps, a 42-entity knowledge graph and dashboard numbers.

```bash
NEXT_PUBLIC_USE_MOCK=true npm run dev
```

On Windows PowerShell: `$env:NEXT_PUBLIC_USE_MOCK="true"; npm run dev`.

Open http://localhost:3000. Mock mode has no signed-in user, so the pages behind sign-in redirect to `/auth/login`. The Playwright tests sign in with a stand-in cookie (`addSessionCookie` in `e2e/helpers.ts`).

You can size the mock graph with `/knowledge?mock_nodes=200`.

### With the backend

1. Start the backend (see the README on the `backend` branch). By default it listens on http://localhost:8000. It accepts browser requests from http://localhost:3000 only; for another address, set `FRONTEND_URL` or `ALLOWED_ORIGINS` in the backend's `.env`.
2. Create `frontend/.env` (it's git-ignored):

   ```bash
   NEXT_PUBLIC_API_URL=http://localhost:8000
   NEXT_PUBLIC_USE_MOCK=false
   # For sign-in; leave empty to use Sift without an account.
   NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co
   NEXT_PUBLIC_SUPABASE_ANON_KEY=<anon key>
   ```

3. `npm run dev`, then open http://localhost:3000.

Without an account you can still research. The answer streams as usual, and the session is kept in this browser only (`localStorage`). Signing in saves sessions on the server and turns on the library, knowledge graph, dashboard, schedules and sharing.

## Configuration

All settings are environment variables, read at build time. Next.js builds `NEXT_PUBLIC_*` values into the browser bundle, so changing one needs a rebuild.

| Variable | Default | What it does |
|---|---|---|
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | Base URL of the Sift backend. The app calls `<url>/api/v1/...`. |
| `NEXT_PUBLIC_USE_MOCK` | unset (off) | `true` uses the built-in sample data everywhere. Any other value uses the backend only; there is no silent fallback to mock data. |
| `NEXT_PUBLIC_SUPABASE_URL` | empty | Supabase project URL, for sign-in with email, Google or GitHub. |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | empty | Supabase anon (public) key. |

The test-only variables are listed under [Testing](#testing).

### Google and GitHub sign-in

Email sign-in works as soon as the two Supabase variables are set. Google and GitHub are off in a new Supabase project. Until you switch one on, its button says that it isn't available yet.

**Both:** in Supabase, open Authentication → URL Configuration. Set the Site URL to the address of your site, and add `<your site>/auth/callback` to the redirect URLs, for example `http://localhost:3000/auth/callback`.

**Google:**

1. In Supabase, open Authentication → Providers → Google and copy the callback URL. It looks like `https://<project>.supabase.co/auth/v1/callback`.
2. In the [Google Auth Platform](https://console.cloud.google.com/auth/overview), create a project and fill in Branding and Audience. Choose External so that any Gmail account can sign in.
3. Under Clients, create an OAuth client of the type "Web application". Add your site's address (`http://localhost:3000`) as a JavaScript origin, and the callback URL from step 1 as a redirect URI.
4. Paste the client ID and secret into Supabase's Google page, switch the provider on, and save. The secret stays in Supabase; Sift never needs it.

Sift asks Google only for the name, email address and profile picture, so users don't have to be on Google's list of test users.

**GitHub:** in GitHub, open Settings → Developer settings → OAuth Apps and create an app with the callback URL from Supabase's GitHub page. Paste its client ID and secret into that page and switch it on.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | Development server with hot reload (Turbopack) on port 3000. |
| `npm run build` | Production build. |
| `npm start` | Serves the production build. |
| `npm run lint` | ESLint (the Next.js config). CI and the milestones use `npm run lint -- --max-warnings=0`. |
| `npm test` | Unit and component tests (Vitest, jsdom). |
| `npm run test:perf` | Timing benchmarks: token render lag and a 1,000-session sidebar. Kept out of `npm test` because timings depend on machine load. |
| `npm run e2e` | Browser tests (Playwright, installed Chrome). |

`npx tsc --noEmit` type-checks the project.

## Deploying

### Vercel

Import the repository, set the root directory to `frontend`, and add the four variables from [Configuration](#configuration). The default Next.js settings work. The backend must accept requests from the Vercel domain, so set `FRONTEND_URL` in the backend's environment to your Vercel address.

### Docker

The image runs Next.js's standalone server (`NEXT_OUTPUT=standalone` is set during the image build). Pass the `NEXT_PUBLIC_*` values as build arguments:

```bash
docker build -t sift-frontend \
  --build-arg NEXT_PUBLIC_API_URL=http://localhost:8000 \
  --build-arg NEXT_PUBLIC_SUPABASE_URL=https://<project>.supabase.co \
  --build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY=<anon key> \
  .
docker run -p 3000:3000 sift-frontend
```

Add `--build-arg NEXT_PUBLIC_USE_MOCK=true` for a demo image that needs no backend. `.env` files are not copied into the image.

## Architecture

### Pages (`src/app`)

| Route | Page | Sign-in |
|---|---|---|
| `/` | Landing with the research composer, then the answer view while a question runs | No |
| `/session/[id]` | A saved session: every turn, its evidence, follow-up questions, share, export, agent trace | Yes, or a share link (`?share=<token>`) |
| `/agents` | The four research agents: what each one does, which ones a kind of question starts, and a button to try one | No |
| `/library` | All sessions with search, sort and filters | Yes |
| `/knowledge` | Knowledge graph (d3) with filters, a list view and the entity inspector | Yes |
| `/dashboard` | Stats, suggested research, activity, source health, top entities | Yes |
| `/settings` | Appearance, research defaults, export, account | Yes |
| `/settings/schedules` | Scheduled research | Yes |
| `/auth/login`, `/auth/signup`, `/auth/callback` | Supabase sign-in | No |

`src/proxy.ts` (Next.js 16's name for middleware) redirects signed-out visitors from the protected routes to `/auth/login?redirect=<path>`. After sign-in, `lib/safe-redirect.ts` only follows paths on this site. With Google and GitHub, that path waits in a 10-minute cookie (`lib/social-auth.ts`) until `/auth/callback` reads it.

### Folders

```
src/
  app/            routes, root layout (fonts, theme, toaster), globals.css (design tokens)
  components/
    layout/       AppShell, AppRail (signed-in sidebar), Header (signed out), MobileNav, SessionSidebar
    landing/      Landing page
    cosmic/       CosmicBackground (the moving starfield; sky.ts is its canvas engine), Planet
    research/     ResearchComposer, ResearchView, ResearchStream, RunProgress, PhaseIndicator,
                  EvidencePanel, CitationCard, SourceToggle, FollowUpInput, Markdown (lazy-loaded)
    agent/        AgentThinking (live reasoning panel), AgentTrace and AgentTraceSheet, AgentTeam (/agents)
    knowledge/    KnowledgeGraph (SVG up to 100 nodes, canvas above), EntityDetail, GraphControls, GraphLegend
    dashboard/    StatTile, SuggestionCards, ActivityChart, SourcePerformance, TopEntities, RecentSessions
    auth/         AuthLayout, LoginForm, SignupForm, SignInToSave, UserMenu
    shared/       EmptyState, ExportMenu, ShareDialog, NotificationBell, SourceChip, Segmented, ThemeToggle
    ui/           shadcn components on Base UI
  hooks/          useResearch, useSSE, useSession, useSessionDetail, useKnowledge, useAnalytics,
                  useSuggestions, useNotifications, useAgentTrace, useSources, useAuth, useReducedMotion
  lib/            API client (api.ts), one module per backend area (sessions, knowledge, schedules,
                  suggestions, agent-trace, analytics), mock-* sample data, preferences, utils
  types/          shared types: research (SSE events), session, knowledge, agent, suggestion, notification
```

### How a research run works

1. `ResearchComposer` collects the question, sources and depth (Quick, Standard or Deep). The defaults come from Settings and are kept in `localStorage`.
2. `useResearch` posts to `/api/v1/research`, or to `/research/{session}/followup` for a follow-up, and reads the SSE stream with `useSSE` (`eventsource-parser` over `fetch`, so the request can carry the sign-in token).
3. Each event updates one reducer: the phase (`RunProgress`, `PhaseIndicator`), per-source status, answer tokens (`ResearchStream`), agent steps (`AgentThinking`), then the final citations.
4. On `complete`, a signed-in run shows "Saved to your library" with a link to the session. A signed-out run is stored in `localStorage` and `SignInToSave` offers to keep it.

If the stream drops before `complete`, the run stops with "Lost the connection to the research server" and a "Try again" button; the question is never sent twice on its own. When the backend sends an `error` event, its message is shown as written.

## API contract

All endpoints are under `NEXT_PUBLIC_API_URL` + `/api/v1`. Signed-in requests send `Authorization: Bearer <Supabase access token>`. The types in `src/types` are the source of truth for the frontend side.

### Research stream (SSE)

`POST /research` with `{ query, sources, depth }`, `POST /research/{session_id}/followup` with `{ query, depth? }` and `POST /suggestions/{id}/execute` all return the same event stream:

| Event | Data |
|---|---|
| `status` | `{ phase, message?, sources_active?, sub_queries? }`. The phases are `planning` (Deep only), `decomposing`, `decomposed`, `searching`, `processing`, `storing`, `retrieving`, `cached` and `synthesizing`. |
| `source_complete` | `{ source, results_count, latency_ms }` |
| `source_error` | `{ source, error, circuit_breaker_open }` |
| `token` | `{ content, citations? }`, one piece of the answer |
| `agent_thinking`, `agent_action`, `agent_action_complete`, `agent_evaluation` | Deep research only: one step of an agent's loop (see `src/types/agent.ts`) |
| `complete` | `{ session_id, sources_used, latency_ms, citations[], errors?, agent?, turn_id? }`. `turn_id` is set when a signed-in Deep run was saved; its trace is at the endpoint below. |
| `error` | `{ message, code }`. `message` is shown to the user as is. |

### REST

| Area | Endpoints |
|---|---|
| Sources | `GET /sources`: name, display name, kind (built-in or plugin) and whether it's available |
| Sessions | `GET /sessions` returns `{ data, meta }`, paged (the app fetches 100 at a time). `GET/PATCH/DELETE /sessions/{id}` |
| Agent trace | `GET /sessions/{id}/turns/{turn_id}/trace`: a 404 means no agent ran for that turn |
| Sharing | `POST /sessions/{id}/share` (make a link), `DELETE /sessions/{id}/share` (turn links off), `GET /sessions/{id}/collaborators`, `DELETE /sessions/{id}/collaborators/{user}` |
| Export | `GET /sessions/{id}/export?format=markdown\|json\|obsidian`, `GET /knowledge/export?format=...` |
| Knowledge | `GET /knowledge/graph`, `GET /knowledge/entities/{name}`, `GET /sessions/{id}/graph` |
| Dashboard | `GET /analytics` |
| Suggestions | `GET /suggestions` (a plain array), `POST /suggestions/refresh`, `POST /suggestions/{id}/dismiss`, `POST /suggestions/{id}/execute` (SSE) |
| Schedules | `GET/POST /schedules`, `PATCH/DELETE /schedules/{id}`, `POST /schedules/{id}/run` |
| Notifications | `GET /notifications`, `PATCH /notifications/{id}/read`, `POST /notifications/read-all` |

Timestamps come with a UTC offset, so the app shows them in the browser's time zone.

## Design system

The look follows `docs/design/Sift_UI_Design_Specification.md` and the design board (`docs/design/sift-design-board.png`).

- **Theme:** dark by default, light available; the choice is stored by `next-themes` under the `theme` key. The colours are CSS variables in `src/app/globals.css` (`:root` for light, `.dark` for dark), mapped onto Tailwind and shadcn names.

  | Token | Dark | Light | Use |
  |---|---|---|---|
  | `--background` | `#0a0a0a` | `#fafafa` | Page |
  | `--raised` | `#24242a` | `#e9e9ee` | Raised surfaces, chips |
  | `--foreground` | `#f5f5f5` | `#0a0a0a` | Text |
  | `--border` | `#303036` | `#e4e4e7` | Borders |
  | `--primary` | `#8655f2` | `#8655f2` | Filled buttons, focus, accents. White text on it passes 4.5:1. |
  | `--orchid` | `#c4a7ff` | `#6d28d9` | Accent text, links, the current phase |
  | `--success` / `--warning` | `#86c995` / `#e5b86a` | `#2f7d45` / `#9a6412` | Status |

  Violet is an accent only, never a page background.
- **Type:** Playfair Display for headings (`font-serif`), Inter for body text (`font-sans`), JetBrains Mono for technical labels such as sources, timings and counts (`font-mono`, `.meta-label`). They're loaded once in `src/app/layout.tsx` with `next/font`. Numbers use lining figures.
- **Shape:** 12 px base radius (`--radius`), `rounded-card` (16 px) and `rounded-panel` (20 px). `.glass-panel` is the translucent card used for the composer, run progress and side panels. Spacing follows Tailwind's 4 px scale.
- **Components:** shadcn components on Base UI in `src/components/ui`. Icons are lucide. Toasts use sonner.
- **Background:** a canvas starfield behind every page (`components/cosmic`). It drifts, and it follows the pointer and the scroll position at three depths. It draws at about 30 frames a second when idle, stops while the tab is hidden, and shows one still frame with reduced motion. Working pages (`useQuietSky`) get a dimmer version, so text stays easy to read.
- **Pointer:** every enabled control shows the hand cursor. Cards marked `data-spotlight` light up under the pointer, `.hover-lift` raises a card, and buttons glow on hover and sink on press.
- **Motion:** CSS (`tw-animate-css` and scroll-driven `.reveal`), plus the canvas above. Every animation is under `motion-safe:` or switched off with `motion-reduce:`. With reduced motion, the knowledge graph places its nodes before the first paint instead of animating them.
- **Only real numbers:** the dashboard and landing show measured values or product facts (6 sources, 3 depths, 3 export formats). There are no invented statistics.

## Testing

| Layer | Command | What it covers |
|---|---|---|
| Unit and component | `npm test` | Hooks (SSE parsing, research reducer, sessions), API modules, components, ARIA attributes (`aria.test.tsx`) |
| Benchmarks | `npm run test:perf` | Token render lag under 50 ms; a 1,000-session sidebar renders and filters quickly |
| Browser, mock | `npm run e2e` | Starts `next dev` on :3100 in mock mode and runs every spec that doesn't need a backend |
| Browser, live | see below | The `*-live.spec.ts` files and live parts of others, against a real backend |

Browser specs worth knowing:

- `a11y.spec.ts`: axe-core on every page, in both themes, with the colour-contrast rule on. It fails on any critical or serious violation and prints any minor ones.
- `keyboard.spec.ts`: every main flow by keyboard only, including focus traps and focus return for dialogs and sheets.
- `reduced-motion.spec.ts`: no running animations when the browser asks for reduced motion.
- `cosmic.spec.ts`: the background moves, follows the pointer, and holds still with reduced motion; the pointer cursor on every control.
- `layout.spec.ts`: 10 pages at 390, 768, 1280 and 1440 px, checking for sideways scrolling, overlapping controls and clipped text.
- `performance.spec.ts`: no d3 or Recharts on pages that don't use them, the dashboard's load time, and JavaScript budgets with `E2E_PROD=1`.
- `screenshots.spec.ts`: writes `docs/screenshots/`. It only runs with `SCREENSHOTS=1`.
- `console-clean.spec.ts`: no console errors or warnings on any page.

A production build gives faster and more realistic runs. Playwright reuses a server that is already on :3100:

```bash
NEXT_PUBLIC_USE_MOCK=true NEXT_PUBLIC_API_URL=http://127.0.0.1:9 npm run build
npx next start -p 3100 &
E2E_PROD=1 npm run e2e
```

### Live tests

Start the backend and `npm run dev` with mock mode off on port 3000, then:

```bash
E2E_BASE_URL=http://localhost:3000 \
E2E_API_URL=http://localhost:8000 \
E2E_API_TOKEN=<access token> \
E2E_VIEWER_TOKEN=<token of a second user> \
E2E_EMPTY_TOKEN=<token of a user with no data> \
npm run e2e
```

The tokens are JWTs the backend accepts (signed with its `SUPABASE_JWT_SECRET`, or real Supabase tokens). The live specs run real searches and model calls, so a full run takes several minutes. Some specs skip themselves when a token is missing.

## Accessibility

- No page has a critical or serious axe-core violation (WCAG 2.1 AA rules, including colour contrast) in either theme, and Lighthouse's accessibility score is 100 on every page measured.
- A "Skip to main content" link is the first tab stop.
- The answer streams into one polite live region (`aria-live="polite"`, `aria-atomic="false"`). Progress ("Searching sources…", "Writing the answer…", "Answer ready") is announced from one status region. Citation markers are named "Source N: title".
- The knowledge graph is one tab stop. Arrow keys move between entities, Enter opens one, and Escape returns focus to the node. The list view is the same data as a plain table.
- Charts have a name and keyboard instructions. Sortable table headers have visible names.
- Every control shows a visible focus ring.
- Not done: no screen-reader session has been recorded with VoiceOver (it's macOS-only and wasn't available). The ARIA attributes above are checked by unit tests instead.

## Performance

Measured against a production build with mock data; the details and method are in [docs/performance.md](performance.md).

- Lighthouse Performance on the home page: 98 on desktop and about 80 on a simulated mid-range phone on slow 4G.
- First Contentful Paint is 0.3 s on desktop and 1.1 s on the phone.
- A 200-node graph draws its first frame about 120 ms after the data arrives.
- The markdown renderer, d3 and Recharts load only on the pages that use them.
- The 200 KB initial JavaScript target is not met (about 340 KB gzipped on the home page); `docs/performance.md` breaks down where it goes.
