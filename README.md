# Sift: frontend

The web app for Sift, a self-hosted research engine. Ask a question and Sift searches several sources at once, streams back an answer with numbered citations, and saves what it learned to your knowledge graph.

Built with Next.js 16, React 19 and Tailwind CSS 4. The API it talks to is on the [`backend`](https://github.com/prashant-aditya/Sift/tree/backend) branch.

![A finished answer with its sources](frontend/docs/screenshots/03-research-complete-dark.png)

## How it works

```
 ResearchComposer          you type a question, pick sources and depth
        │
        ▼
 useResearch + useSSE      sends it: POST /api/v1/research
        │
        ▼
 FastAPI backend           does the research, streams events back (SSE)
        │
        ├── progress, sources ──▶ RunProgress       what is being searched
        ├── agent steps (Deep) ─▶ AgentThinking     live reasoning
        ├── answer tokens ──────▶ ResearchStream    the answer as it's written
        └── complete ───────────▶ EvidencePanel     numbered citations
                                       │
                      ┌────────────────┴────────────────┐
                  signed in                        signed out
                      ▼                                 ▼
            saved on the server:              kept in this browser
            library, dashboard,               only (localStorage)
            knowledge graph
```

## Quick start

You need Node.js 20.

```bash
git clone -b frontend https://github.com/prashant-aditya/Sift.git
cd Sift/frontend
npm ci
```

Create `frontend/.env`:

```bash
NEXT_PUBLIC_API_URL=http://localhost:8000
# true = built-in sample data, no backend needed
NEXT_PUBLIC_USE_MOCK=false

# For sign-in; leave empty to use Sift without an account
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_ANON_KEY=
```

Then run `npm run dev` and open http://localhost:3000.

## Commands

Run these in `frontend/`:

| Command | What it does |
|---|---|
| `npm run dev` | Development server |
| `npm run build` | Production build |
| `npm run lint` | Lint |
| `npm test` | Unit and component tests |
| `npm run e2e` | Browser tests (Playwright) |

## Folders

```
frontend/
  src/app/          pages
  src/components/   UI, grouped by feature
  src/hooks/        research stream, sessions, sign-in
  src/lib/          API client and sample data
  src/types/        shared types
  e2e/              browser tests
  docs/             guide, roadmap, screenshots
```

## More

- [Guide](frontend/docs/GUIDE.md): every page, the API contract, design system, testing and deployment
- [Performance](frontend/docs/performance.md): measurements against the targets
- [Roadmap](frontend/docs/ROADMAP.md): the day-by-day plan and what's done
