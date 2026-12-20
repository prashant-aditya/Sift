# Sift --- UI/UX Design Specification

## Design direction

**Editorial Dark + Liquid Glass + Scientific Minimalism**

Sift should feel like a calm, precise research instrument---not a
generic chatbot. Its interface should make the research process visible:
question → sub-queries → parallel source search → ranked evidence →
cited synthesis → persistent knowledge graph.

The visual system uses a **true black foundation**, charcoal surfaces,
restrained silver typography, and a small amount of violet as an
interaction accent. Purple is not the base color.

## 1. Product experience goals

Sift is a self-hostable AI research engine. A user submits a complex
question; Sift decomposes it into focused sub-queries, searches
DuckDuckGo, Wikipedia, Hacker News, Reddit, and ArXiv in parallel, ranks
passages using hybrid BM25 + vector retrieval, and streams a cited
answer. Each session is saved as a knowledge graph that can be revisited
and exported, including to Obsidian.

The UI should communicate:

-   **Evidence first:** citations and source details are easy to
    inspect.
-   **Visible progress:** users can see decomposition, searching,
    retrieval, synthesis, and completion.
-   **Calm information density:** clear hierarchy and whitespace keep
    research readable.
-   **Connected knowledge:** graph entities link back to the sessions
    and evidence that created them.
-   **Self-hostable confidence:** emphasize transparency, control, and
    exportability.

## 2. Visual language

Use four complementary styles:

  -----------------------------------------------------------------------
  Style                   Where to use it         Guidance
  ----------------------- ----------------------- -----------------------
  Scientific minimalism   Research workspace,     Strong hierarchy, quiet
                          source panel, graph     surfaces, useful data
                                                  visualization

  Editorial design        Landing hero, report    Large elegant serif
                          titles, section         display type, concise
                          headings                copy

  Liquid glass            Search composer,        Translucent surfaces
                          overlays, floating      and blur used
                          controls                selectively

  Bento grid              Dashboard, library      Modular cards for
                          overview, analytics     summaries, not for
                                                  dense reading
  -----------------------------------------------------------------------

Suggested balance: 40% scientific minimalism, 25% editorial design, 20%
liquid-glass accents, 15% bento composition. These are art-direction
weights, not literal CSS measurements.

### Black-first palette

  -----------------------------------------------------------------------
  Token                   Hex                     Role
  ----------------------- ----------------------- -----------------------
  True black              `#000000`               Main page background
                                                  and deep negative space

  Obsidian                `#0A0A0A`               Primary app canvas

  Charcoal                `#141414`               Navigation and
                                                  secondary regions

  Raised surface          `#1C1C1F`               Cards and panels

  Slate                   `#24242A`               Elevated panels and
                                                  hover surfaces

  Silver                  `#A1A1AA`               Muted labels and
                                                  secondary text

  Primary text            `#F5F5F5`               Main content and
                                                  headings

  Violet accent           `#8B5CF6`               Selected states, focus,
                                                  primary CTA

  Soft orchid             `#C4A7FF`               Rare brand highlight /
                                                  gradient endpoint

  Border                  `#303036`               Hairlines and panel
                                                  boundaries

  Success                 `#86C995`               Completed research
                                                  steps

  Warning                 `#E5B86A`               Partial failure or
                                                  attention state
  -----------------------------------------------------------------------

**Important:** black and charcoal are the base. Violet is an accent
only. Do not make large purple backgrounds or purple cards the default.

### Typography

-   **Display / editorial:** Playfair Display, Instrument Serif, or
    Cormorant Garamond. Use for the landing headline and occasional
    report titles.
-   **UI / body:** Inter. Use for navigation, buttons, labels,
    paragraphs, tables, and dense workspace content.
-   **Technical:** JetBrains Mono. Use for source domains, IDs,
    timestamps, query tokens, and code.

Suggested desktop type scale:

  Role           Size / line height Usage
  ------------ -------------------- -----------------------
  Display XL        72--88px / 0.95 Landing hero
  H1                40--48px / 1.05 Page title
  H2                 24--30px / 1.2 Major section
  H3                 16--20px / 1.3 Card and panel title
  Body               14--16px / 1.5 Reading content
  Meta               11--12px / 1.4 Labels and timestamps

### Shape, spacing, and depth

-   Use a 4px base spacing scale; common gaps: 8, 12, 16, 24, 32, 48,
    64px.
-   Card radius: 12--16px; large composer: 18--22px; chips: fully
    rounded.
-   Use thin, subtle borders. Shadows should be restrained.
-   Glass panels should use a dark translucent fill, a 1px subtle
    border, and approximately 14--20px backdrop blur.
-   Keep text on a sufficiently opaque surface. Do not sacrifice
    readability for blur.

## 3. Landing page

### Layout

1.  **Top navigation:** Sift wordmark; How it works, Sources, API,
    Pricing; Sign in and Get started.
2.  **Hero label:** a small descriptor such as "AI-powered deep research
    engine."
3.  **Hero headline:** "Knowledge, connected." Use elegant serif
    typography, with a restrained accent on one word.
4.  **Supporting copy:** "Ask complex questions. Get cited answers.
    Explore the bigger picture."
5.  **Research composer:** multiline prompt input, source chips, depth
    selector, and primary Research button.
6.  **Trust strip:** only real, measured product metrics. Avoid invented
    response-time or accuracy claims.
7.  **Example prompts:** three clickable examples that populate the
    composer.
8.  **Below the fold:** explain query decomposition, source search,
    ranking, citations, knowledge graph, self-hosting, and export.

### Composer behavior

-   Multiline input with a clear placeholder.
-   Source chips for DuckDuckGo, Wikipedia, Hacker News, Reddit, and
    ArXiv.
-   Quick / Standard / Deep depth selector.
-   Primary action labelled "Research".
-   Visible disabled, focus, validation, and submitting states.
-   On submit, transition into the research workspace and preserve the
    question.

## 4. Research workspace --- highest priority

Use a three-region desktop layout:

  -----------------------------------------------------------------------
  Region                  Contents                Behavior
  ----------------------- ----------------------- -----------------------
  Left rail (220--260px)  New research, recent    Collapsible; searchable
                          sessions, projects,     session list
                          Library, Knowledge      
                          Graph, Settings         

  Answer canvas           Question title,         Main reading area;
  (flexible)              progress, streamed      preserve reading
                          answer, citations,      position
                          follow-up input         

  Evidence panel          Ranked sources, type,   Filter and sort;
  (300--360px)            title, domain, date,    selecting a source
                          excerpt                 highlights its
                                                  citations
  -----------------------------------------------------------------------

### Research progress states

  -----------------------------------------------------------------------
  State                               UI feedback
  ----------------------------------- -----------------------------------
  Decomposing                         "Breaking your question into
                                      focused searches..." and show
                                      sub-queries

  Searching                           Per-source activity: queued,
                                      searching, complete, unavailable

  Retrieving                          "Comparing passages and ranking
                                      relevant evidence."

  Synthesizing                        Stream the answer with a clear
                                      generation status

  Complete                            Cited answer, source list, save and
                                      export actions

  Partial / error                     Preserve completed evidence,
                                      explain failed sources, allow retry
  -----------------------------------------------------------------------

### Citation behavior

Every `[n]` marker must be clickable and map to a real source record. On
hover or click, show:

-   Source title and domain
-   Publication date when available
-   Relevant excerpt
-   Retrieval context / why it was included
-   Open-source action

Never invent citation numbers or detach citations from their source IDs.
Citation mapping must remain correct during streaming and after a
session is reopened.

## 5. Knowledge graph

The graph is a major product differentiator.

-   Large canvas with pan, zoom, fit-to-view, and minimap.
-   Nodes encode entity type using shape or restrained color.
-   Relationships have readable labels on selection or hover.
-   Right-side inspector shows entity summary, linked sessions,
    neighboring entities, relationships, and export actions.
-   Search entities and filter by type, session, or date.
-   Clicking a node reveals the research sessions and citations
    supporting it.
-   Provide a list/table fallback for accessibility and dense graphs.

Do not make the graph purely decorative. It must help users navigate
from an entity to the research evidence behind it.

## 6. Library and research history

Use a searchable list for serious retrieval. Use bento cards for
overview metrics or featured recent sessions.

Each session item should show:

-   Question or title
-   Created / updated date
-   Source count
-   Status
-   Short summary
-   Tags or project
-   Knowledge graph indicator

Support search, sort by recent/title/updated, and filters by project,
date, and source type.

Actions: reopen, rename, move to project, export, duplicate research,
and delete with confirmation.

## 7. Dashboard

The dashboard should summarize research activity without overwhelming
the user.

Suggested modules:

-   Recent research sessions
-   Saved knowledge graphs
-   Research volume over time
-   Most-used sources
-   Scheduled runs (when implemented)
-   Recent exports or activity

Only show metrics that are actually measured by the backend. Avoid
placeholder numbers in production.

## 8. Scheduled research and AI agents --- future-ready UI

Prepare the information architecture, but do not imply features exist
before the backend supports them.

### Scheduled research

Reserve UI patterns for schedule name, query, selected sources, depth,
cadence, timezone, next run, run history, pause/resume, and failure
state.

### ReAct-style agents

Plan for an agent run timeline, tool/action trace, approval checkpoints,
stop/cancel controls, and final report. Clearly distinguish agent
actions from the final synthesized answer.

### Additional scale areas

-   Analytics with verified metrics
-   Collaborative research spaces and project roles
-   More source integrations
-   Saved search templates
-   Research collections and export formats

## 9. Component library

  -----------------------------------------------------------------------
  Component               Visual treatment        States / behavior
  ----------------------- ----------------------- -----------------------
  Research composer       Raised charcoal         Idle, focus, typing,
                          surface, subtle border, disabled, submitting,
                          selective blur          validation error

  Source chip             Compact pill with       Selected, unselected,
                          source icon/name        unavailable, loading

  Depth selector          Segmented Quick /       Selected state clear
                          Standard / Deep control through fill and label

  Primary button          Violet accent fill,     Default, hover, focus,
                          high-contrast label     pressed, loading,
                                                  disabled

  Citation marker         Inline superscript or   Hover preview, focus,
                          compact pill            selected, unavailable

  Source card             Title, domain, type,    Ranked, selected,
                          date, excerpt           expanded, failed

  Status step             Small icon plus short   Queued, active,
                          verb phrase             complete, warning,
                                                  failed

  Graph node              Type-aware node with    Default, hover,
                          selected outline        selected, dimmed,
                                                  keyboard focus

  Toast                   Small, unobtrusive      Success, info, warning,
                          feedback                error
  -----------------------------------------------------------------------

### Motion guidelines

-   150--220ms for hover and focus transitions.
-   220--350ms for panel and drawer transitions.
-   Streaming text is the main progress animation; avoid unrelated
    looping spinners.
-   Graph motion should be subtle and user-controlled.
-   Respect `prefers-reduced-motion`.
-   Use skeletons only when the final layout is known.

## 10. Responsive behavior

  -----------------------------------------------------------------------
  Breakpoint                          Layout
  ----------------------------------- -----------------------------------
  ≥1280px                             Three-column research workspace;
                                      full graph inspector; expanded
                                      history rail

  768--1279px                         Collapsible left rail; evidence
                                      panel as drawer; two-column
                                      dashboard

  \<768px                             Single-column answer; sources and
                                      research steps as tabs/drawers;
                                      simplified graph controls
  -----------------------------------------------------------------------

On mobile, show the answer first. Sources and research steps should be
accessible tabs or drawers. Keep the question title and run status
visible while scrolling.

## 11. Accessibility

-   Meet WCAG AA contrast targets for normal text and controls.
-   All buttons, chips, tabs, graph controls, and citation links must be
    keyboard operable.
-   Use semantic headings, landmarks, labels, and descriptive accessible
    names.
-   Announce meaningful research status changes without announcing every
    streamed token.
-   Do not rely on color alone for selected, failed, or complete states.
-   Support zoom, reflow, reduced motion, and visible focus indicators.
-   Provide a textual/list representation of the knowledge graph.

## 12. Suggested Next.js implementation

Adapt to the packages already installed. Avoid introducing duplicate
component libraries.

  Concern           Suggested approach
  ----------------- ----------------------------------------------
  Styling           Tailwind CSS + CSS variables
  Primitives        shadcn/ui + Radix
  Icons             Lucide
  Motion            Framer Motion
  Knowledge graph   React Flow
  Charts            Recharts, only for useful measured metrics
  Streaming         Preserve the existing SSE integration
  API               Typed REST clients and explicit event models

Suggested component organization:

``` text
app/
  (marketing)/
    page.tsx
    how-it-works/page.tsx
    sources/page.tsx
  (app)/
    layout.tsx
    research/page.tsx
    research/[sessionId]/page.tsx
    library/page.tsx
    graph/page.tsx
    settings/page.tsx

components/
  shell/        # AppSidebar, Topbar, MobileNav
  research/     # ResearchComposer, RunTimeline, AnswerStream
  citations/    # CitationMarker, SourceCard, SourceInspector
  graph/        # KnowledgeCanvas, EntityInspector, GraphToolbar
  library/      # SessionList, SessionCard, ProjectFilters
  ui/           # shared primitives and tokens

lib/
  api/          # typed REST clients
  sse/          # event parsing and stream lifecycle
  design/       # tokens and theme helpers
```

### Implementation rules

-   Keep API/SSE behavior separate from presentational components.
-   Use typed event models and explicit loading/error states.
-   Do not replace working backend integration with mocked data during
    redesign.
-   Use fixtures only in isolated visual tests or Storybook.
-   Handle partial streams, reconnects, source failures, empty sessions,
    and long answers.
-   Keep stable session/source/entity IDs in React keys and URLs.
-   Use server components for static structure where useful; client
    components for interactive composer, stream, graph, and filters.

## 13. Starter CSS tokens

``` css
:root {
  --bg: #000000;
  --surface-1: #0A0A0A;
  --surface-2: #141414;
  --surface-3: #1C1C1F;
  --surface-raised: #24242A;
  --border: #303036;
  --text: #F5F5F5;
  --text-muted: #A1A1AA;
  --accent: #8B5CF6;
  --accent-soft: #C4A7FF;
  --success: #86C995;
  --warning: #E5B86A;
  --radius-card: 16px;
  --radius-panel: 20px;
}

.glass-panel {
  background: rgba(20, 20, 20, 0.78);
  border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 20px;
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  box-shadow: 0 18px 60px rgba(0, 0, 0, 0.42);
}

.interactive:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 3px;
}

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    transition-duration: 0.01ms !important;
  }
}
```

Use violet gradients sparingly for primary actions or a small brand
highlight. Avoid purple as a large page background.

## 14. Phased redesign plan

  -----------------------------------------------------------------------
  Phase                   Deliverable             Acceptance criteria
  ----------------------- ----------------------- -----------------------
  0 --- Foundation        Tokens, fonts, spacing, Consistent across
                          app shell, primitives   routes; responsive nav;
                                                  focus states

  1 --- Research core     Composer, depth/source  Existing SSE and REST
                          controls, run timeline, work; citations resolve
                          streamed answer         to real source records

  2 --- Evidence UX       Source panel, citation  Every cited source can
                          preview, filters,       be inspected
                          failure states          

  3 --- Knowledge graph   Canvas, entity          Graph remains connected
                          inspector,              to sessions and
                          search/filter, export   evidence

  4 --- Library           Session history,        Sessions can be found
                          projects, search,       and reopened
                          sorting, export         

  5 --- Scale features    Scheduled research,     Only ship controls
                          agent timeline,         backed by implemented
                          analytics               API capabilities
  -----------------------------------------------------------------------

### Definition of done

-   Visual hierarchy is consistent across landing, research, graph, and
    library.
-   Critical flows work with real API data; no accidental demo values
    remain.
-   Every citation maps to the correct source and remains usable during
    and after streaming.
-   Search failures and partial results are explained.
-   Layouts work at desktop, tablet, and mobile widths.
-   Keyboard, focus, reduced-motion, and contrast checks are complete.
-   Performance is checked with realistic long answers and large
    knowledge graphs.

## Final art direction

**Sift should feel like a calm, precise research instrument with an
editorial identity.** The black foundation creates focus and depth;
silver typography keeps the interface restrained; violet is reserved for
meaningful interaction states.

The signature experience is the visible chain:

**Question → Sub-queries → Sources → Ranked evidence → Cited synthesis →
Persistent knowledge graph**

Make that chain visible throughout the product. This is what will
distinguish Sift from a generic AI chat interface.
