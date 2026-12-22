# Frontend performance (Day 28)

Measured on 22 Dec 2026, after the moving background was added, against a production build (`next build` and `next start`) with mock data, so backend speed isn't part of these numbers. All Lighthouse runs use Lighthouse 12.8 in headless Chrome, in two modes:

- **Desktop:** the `--preset=desktop` setting.
- **Phone:** Lighthouse's default, which simulates a mid-range phone on slow 4G (150 ms round trip, 1.6 Mbit/s, CPU slowed 4×).

## Results against the roadmap targets

| Metric | Target | Desktop | Phone (simulated) | Met |
|---|---|---|---|---|
| First Contentful Paint | under 1.5 s | 0.3 s | 1.1 s | Yes |
| Largest Contentful Paint | under 2.5 s | 1.0 s | 5.0 s | Desktop only |
| Time to Interactive | under 3.5 s | 1.0 s | 5.0 s | Desktop only |
| Token rendering lag | under 50 ms after the SSE event | median 17.6 ms, p95 27.6 ms | — | Yes |
| Knowledge graph, 200 nodes | under 1 s to render | first frame 123 ms after the data | — | Yes |
| Dashboard load | under 2 s | charts on screen 0.6–1.1 s after navigation | 6.7 s LCP | Desktop only |
| Initial JS, gzipped | under 200 KB | 342 KB on the home page | same | **No** |
| Lighthouse Performance, home | 90 or more | 94–98 (median 98) | 79–80 (median 80) | Desktop only |

Notes on the rows:

- **Token rendering lag** is measured in the unit test environment, so it includes no browser paint. See `src/__tests__/tokenLag.perf.test.tsx`. Results move a few milliseconds between runs (another run: median 16.6 ms, p95 32.3 ms).
- **Knowledge graph:** `e2e/knowledge.spec.ts` logs the time to first frame on every run.
- **Dashboard load** is checked by `e2e/performance.spec.ts`.
- **Initial JS:** see the next section.

## Every page

| Page | Desktop | Phone | Accessibility | Best practices | Initial JS (gzipped) |
|---|---|---|---|---|---|
| `/` | 98 | 80 | 100 | 100 | 342 KB |
| `/agents` | 99 | 81 | 100 | 100 | 313 KB |
| `/auth/login` | 98 | 75 | 100 | 100 | 382 KB |
| `/library` | 99 | 85 | 100 | 100 | 322 KB |
| `/dashboard` | 94 | 75 | 100 | 100 | 316 KB, plus the charts once the page renders |
| `/knowledge` | 98 | 77 | 100 | 96¹ | 309 KB, plus the graph once the page renders |
| `/settings` | 99 | 81 | 100 | 100 | 312 KB |
| `/settings/schedules` | 98 | 78 | 100 | 100 | 389 KB |
| `/session/[id]` | 97 | 69 | 100 | 100 | 350 KB² |

¹ The graph's 11 px node labels fail Lighthouse's "legible font sizes" check on phones. Desktop scores 100.

² Measured before the background was added; the other sizes are from `e2e/performance.spec.ts` with it.

**The moving background** adds 2–3 KB up front (the drawing code loads after the page). With motion turned off, the session page's phone score went from a median of 67 to 70, about the same as the spread between runs.

**Initial JS** is the set of scripts a page's HTML loads, compressed with gzip, without the legacy `noModule` polyfills (modern browsers skip them) and without links prefetched later. Phone scores vary between runs, by up to 8 points on the session page. The table shows the median of three runs for `/`, and on the phone for `/settings/schedules` and `/session/[id]`; the rest are one run. The signed-in pages were measured with the test sign-in cookie, and `/session/[id]` on the mock session `s-001`.

## Why the phone numbers and the 200 KB target aren't met

On the simulated phone, the largest element on the home page is the headline. It's in the server HTML and paints at 0.6 s in the unthrottled trace. Lighthouse's phone model adds the download and run time of every script the page requests up front, so LCP and TTI follow the JavaScript size.

The initial JavaScript on every page includes:

| Part | Gzipped |
|---|---|
| React 19 and the Next.js 16 runtime | about 124 KB |
| Supabase auth client, date-fns and tailwind-merge | about 42 KB |
| Base UI (menus, dialogs, tooltips, sheets) | about 64 KB |
| lucide icons and the sonner toaster | about 22 KB |
| The app's own code | the rest |

So 200 KB would mean dropping core libraries, not tuning.

**What would help next:**
- Loading the Supabase client only for signed-in pages.
- Rendering the landing page's composer without Base UI.
- Moving the app shell's menus and tooltips behind interaction.

## What changed

| Change | Effect |
|---|---|
| The Markdown renderer (react-markdown + remark-gfm) loads only when an answer is shown, and starts loading as soon as a run starts (`components/research/LazyMarkdown.tsx`). Before, the home and session pages loaded it up front. | Home initial JS from about 380 KB to 339 KB. Phone score from 77 to 79–83; TBT from 280 ms to 90–180 ms. |
| The session sidebar shows the newest 100 sessions, and "Show more" adds 100 at a time. Search still covers every session; the Library lists them all. | With 1,000 sessions (jsdom): first render from 614 ms to 126 ms, filtering from 1,674 ms to 71 ms. |

Tried and reverted: not preloading the JetBrains Mono font. The phone score didn't change beyond noise, and the late font swap shifted the dashboard layout (CLS 0.095).

## Already in place, checked

- **d3** loads only on `/knowledge` (`next/dynamic`), and **Recharts** only on `/dashboard` (both charts use `next/dynamic`). `e2e/performance.spec.ts` checks every main page for both, with prefetching blocked.
- **Evidence panel on phones:** the sheet's content mounts only while it's open (Base UI dialogs unmount when closed).
- **`next/image`:** not applicable. The app has no raster images; icons are SVG components.
- **`react-window`:** not added. The sidebar shows 100 rows at a time instead (see above), so there's no new dependency.
- **react-markdown plugins:** only `remark-gfm`, with no rehype plugins. Raw HTML in answers is not rendered.

## Run it again

```bash
# Production build with mock data, served on :3100
NEXT_PUBLIC_USE_MOCK=true NEXT_PUBLIC_API_URL=http://127.0.0.1:9 \
  NEXT_PUBLIC_SUPABASE_URL= NEXT_PUBLIC_SUPABASE_ANON_KEY= npx next build
npx next start -p 3100

# Library checks, JS budgets and dashboard time (reuses the server on :3100)
E2E_PROD=1 npx playwright test performance

# Token lag, and the sidebar with 1,000 sessions (one file at a time; `npm test` skips them)
npm run test:perf

# Lighthouse (phone; add --preset=desktop for desktop)
npx lighthouse http://localhost:3100/ --only-categories=performance --chrome-flags="--headless=new"
```

The JS budgets in `e2e/performance.spec.ts` sit just above today's sizes, so a test fails when a page grows.
