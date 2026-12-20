"use client";

import { useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  CircleCheck,
  Globe,
  List,
  Network,
  Play,
  Search,
  SlidersHorizontal,
} from "lucide-react";

import { ResearchComposer } from "@/components/research/ResearchComposer";
import { Wordmark } from "@/components/shared/Wordmark";
import { useSources } from "@/hooks/useSources";
import { API_BASE_URL } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { cn } from "@/lib/utils";
import type { ResearchDepth } from "@/types/research";

const EXAMPLES = [
  "How do Raft and Paxos differ in practice?",
  "Kafka vs RabbitMQ for event sourcing",
  "What changed in WebAssembly in 2025?",
];

const CHAIN = [
  { icon: Search, title: "Question", text: "You ask in plain language." },
  { icon: SlidersHorizontal, title: "Sub-queries", text: "Sift splits it into focused searches." },
  { icon: Globe, title: "Sources", text: "Each search runs on the sources you pick, in parallel." },
  { icon: List, title: "Ranked evidence", text: "Passages are scored with BM25 and vectors, then ranked." },
  { icon: CircleCheck, title: "Cited synthesis", text: "The answer streams in; every claim links to its source." },
  { icon: Network, title: "Knowledge graph", text: "Entities and links join your graph for next time." },
];

// Fixed star positions (percent of the hero), so server and client match.
const STARS: [number, number, number, number][] = [
  [6, 12, 2, 0.5], [14, 64, 1, 0.4], [22, 30, 2, 0.6], [31, 8, 1, 0.5], [38, 72, 2, 0.3],
  [47, 18, 1, 0.6], [55, 84, 1, 0.4], [63, 10, 2, 0.5], [71, 58, 1, 0.5], [79, 26, 2, 0.4],
  [86, 76, 1, 0.6], [93, 14, 2, 0.5], [9, 88, 1, 0.4], [66, 40, 1, 0.3], [27, 50, 1, 0.4],
  [88, 44, 1, 0.5], [44, 92, 2, 0.3], [17, 38, 1, 0.5],
];

interface LandingProps {
  isStreaming: boolean;
  onSubmit: (query: string, sources: string[], depth: ResearchDepth) => void;
  /** Signed in: show only the hero and composer, without the product tour. */
  signedIn?: boolean;
}

export function Landing({ isStreaming, onSubmit, signedIn = false }: LandingProps) {
  const [query, setQuery] = useState(() => {
    if (typeof window === "undefined") return "";
    return new URL(window.location.href).searchParams.get("q")?.slice(0, 2000) ?? "";
  });
  const { sources } = useSources();

  const fillExample = (text: string) => {
    setQuery(text);
    requestAnimationFrame(() =>
      document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Research query"]')?.focus(),
    );
  };

  return (
    <div className="relative isolate overflow-hidden bg-deep text-foreground">
      {/* Decoration: a star field and a planet's lit edge (dark theme only). */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 -z-10 hidden dark:block">
        {STARS.map(([x, y, s, o], i) => (
          <span
            key={i}
            className="absolute rounded-full bg-white"
            style={{ left: `${x}%`, top: `${y * 9}px`, width: s, height: s, opacity: o }}
          />
        ))}
        <div
          className="absolute -right-64 top-36 size-[660px] rounded-full"
          style={{
            background: "radial-gradient(circle at 65% 40%, #121218 0%, #050507 62%)",
            boxShadow:
              "inset 30px 0 70px -22px rgba(196,167,255,0.45), -40px 0 140px -50px rgba(139,92,246,0.40)",
          }}
        />
        <div className="absolute -left-96 top-64 size-[900px] rounded-full border border-[rgba(196,167,255,0.10)]" />
      </div>

      <section
        aria-labelledby="hero-title"
        className={cn(
          "mx-auto flex max-w-[1200px] flex-col items-center px-4 text-center sm:px-6",
          signedIn ? "pb-16 pt-14 sm:pt-20" : "pb-16 pt-16 sm:pb-20 sm:pt-24",
        )}
      >
        <p className="meta-label !text-orchid">AI-powered deep research engine</p>
        <h1
          id="hero-title"
          className="mt-5 font-serif text-[clamp(52px,9vw,88px)] font-normal leading-[0.95] tracking-[-0.02em]"
        >
          Knowledge,
          <br />
          <span className="bg-gradient-to-r from-[#6d28d9] to-[#8b5cf6] bg-clip-text pr-[0.06em] italic text-transparent dark:from-[#ede4ff] dark:via-[#c4a7ff] dark:to-[#8b5cf6]">
            connected.
          </span>
        </h1>
        <p className="mb-10 mt-7 max-w-[520px] text-[17px] leading-relaxed text-muted-foreground">
          Ask complex questions. Get cited answers.
          <br className="hidden sm:block" /> Explore the bigger picture.
        </p>

        <ResearchComposer
          isStreaming={isStreaming}
          onSubmit={onSubmit}
          query={query}
          onQueryChange={setQuery}
          className="max-w-[760px]"
        />

        <div className="mt-6 flex max-w-[760px] flex-wrap items-center justify-center gap-x-4 gap-y-2 text-[13px]">
          <span className="meta-label !text-[10px]">Try</span>
          {EXAMPLES.map((e) => (
            <button
              key={e}
              type="button"
              onClick={() => fillExample(e)}
              className="rounded-md text-orchid underline-offset-4 transition-colors hover:text-foreground hover:underline"
            >
              {e}
            </button>
          ))}
        </div>
      </section>

      {!signedIn && (
        <>
          <section
            aria-label="Sift at a glance"
            className="mx-auto mb-24 grid max-w-[860px] grid-cols-1 gap-y-6 px-4 sm:grid-cols-3 sm:px-6"
          >
            {[
              [String(sources.length || 6), "Sources searched in parallel"],
              ["3", "Research depths"],
              ["3", "Export formats"],
            ].map(([n, label], i) => (
              <div
                key={label}
                className={cn("text-center", i > 0 && "sm:border-l sm:border-border")}
              >
                <p className="font-serif text-5xl leading-none">{n}</p>
                <p className="mt-2 text-[13px] text-muted-foreground">{label}</p>
              </div>
            ))}
          </section>

          <section
            id="how-it-works"
            aria-labelledby="how-title"
            className="scroll-mt-20 border-y border-border bg-background"
          >
            <div className="mx-auto max-w-[1200px] px-4 py-24 sm:px-6">
              <p className="meta-label !text-orchid">How it works</p>
              <h2 id="how-title" className="mt-3 font-serif text-[clamp(32px,4vw,44px)] font-normal leading-tight">
                From question to cited answer
              </h2>
              <p className="mb-11 mt-3 max-w-[560px] text-[15px] leading-relaxed text-muted-foreground">
                Every step is visible while it runs, so you can see where each part of the answer came from.
              </p>
              <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
                {CHAIN.map(({ icon: Icon, title, text }, i) => (
                  <li key={title} className="flex flex-col gap-2.5 rounded-[16px] border border-border bg-card p-5">
                    <span className="flex items-center justify-between">
                      <Icon className="size-5 text-orchid" aria-hidden="true" />
                      <span className="font-mono text-[10px] text-muted-foreground">Step {i + 1}</span>
                    </span>
                    <span className="text-sm font-semibold">{title}</span>
                    <span className="text-[13px] leading-relaxed text-muted-foreground">{text}</span>
                  </li>
                ))}
              </ol>
            </div>
          </section>

          <section aria-labelledby="feat-title" className="mx-auto max-w-[1200px] px-4 py-24 sm:px-6">
            <p className="meta-label !text-orchid">What you get</p>
            <h2 id="feat-title" className="mb-10 mt-3 font-serif text-[clamp(32px,4vw,44px)] font-normal leading-tight">
              Research you can check, keep and reuse
            </h2>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3">
              <Feature title="Evidence you can check" text="Ranked sources sit beside the answer. Pick one to see every place it is cited.">
                <div className="flex flex-col gap-2">
                  {[
                    ["1", "Raft (algorithm)", "en.wikipedia.org · 2025", true],
                    ["2", "In Search of an Understandable Consensus Algorithm", "raft.github.io · 2014", false],
                  ].map(([n, t, d, on]) => (
                    <div
                      key={String(n)}
                      className={cn(
                        "flex gap-2.5 rounded-xl border p-2.5",
                        on ? "border-primary/60 bg-primary/[0.08]" : "border-border bg-surface-2",
                      )}
                    >
                      <span className={cn("flex size-5 shrink-0 items-center justify-center rounded-md font-mono text-[10px]", on ? "bg-primary text-primary-foreground" : "bg-raised text-muted-foreground")}>
                        {n}
                      </span>
                      <span className="flex min-w-0 flex-col gap-0.5">
                        <span className="truncate text-xs font-medium">{t}</span>
                        <span className="font-mono text-[10px] text-muted-foreground">{d}</span>
                      </span>
                    </div>
                  ))}
                </div>
              </Feature>
              <Feature title="A graph of what you know" text="Each answer adds entities and links. Click one to reopen the research behind it.">
                <svg aria-hidden="true" viewBox="0 0 340 150" className="h-[150px] w-full">
                  <g className="stroke-border" strokeWidth="1">
                    <line x1="170" y1="75" x2="70" y2="40" />
                    <line x1="170" y1="75" x2="275" y2="45" />
                    <line x1="170" y1="75" x2="95" y2="118" />
                    <line x1="170" y1="75" x2="258" y2="116" />
                  </g>
                  <circle cx="170" cy="75" r="22" fill="rgba(139,92,246,0.25)" stroke="#8B5CF6" strokeWidth="1.5" />
                  {[[70, 40, 11], [275, 45, 11], [95, 118, 9], [258, 116, 9]].map(([x, y, r]) => (
                    <circle key={`${x}`} cx={x} cy={y} r={r} className="fill-card stroke-muted-foreground/50" />
                  ))}
                  <text x="170" y="79" textAnchor="middle" fontSize="10" className="fill-foreground">raft</text>
                  <text x="70" y="64" textAnchor="middle" fontSize="10" className="fill-muted-foreground">paxos</text>
                  <text x="275" y="69" textAnchor="middle" fontSize="10" className="fill-muted-foreground">etcd</text>
                </svg>
              </Feature>
              <Feature title="Research on a schedule" text="Pick topics and a time. Sift reruns them and tells you what changed.">
                <div className="flex flex-col gap-1.5 rounded-xl border border-border bg-surface-2 p-3">
                  <span className="text-[13px] font-medium">Distributed databases, weekly digest</span>
                  <span className="font-mono text-[10px] uppercase tracking-[0.06em] text-muted-foreground">Weekly · 07:00 UTC · 3 sources</span>
                  <span className="text-xs text-success">Active · notifies you when results change</span>
                </div>
              </Feature>
              <div id="self-hosting" className="scroll-mt-20">
                <Feature title="Runs on your machine" text="Self-host with Docker: FastAPI, Celery, Redis and a local vector store. Your research stays yours.">
                  <pre className="overflow-x-auto rounded-xl border border-border bg-deep p-3 font-mono text-xs leading-relaxed">
                    <span className="text-orchid">$</span> docker compose up -d{"\n"}
                    <span className="text-orchid">$</span> open http://localhost:3000
                  </pre>
                </Feature>
              </div>
              <Feature title="Take it with you" text="Export a session as Markdown or JSON, or your whole graph as an Obsidian vault with working links.">
                <div className="flex flex-wrap gap-2">
                  {["Markdown", "JSON", "Obsidian vault"].map((f) => (
                    <span key={f} className="rounded-full border border-border px-3 py-1 text-xs">{f}</span>
                  ))}
                </div>
              </Feature>
              <Feature title="Research agents" soon text="Deep mode will plan, search and check its own work, with every step shown.">
                <p className="text-xs text-muted-foreground">Coming in a later release.</p>
              </Feature>
            </div>
          </section>

          <section className="mx-auto flex max-w-[1200px] flex-col items-center px-4 pb-24 text-center sm:px-6">
            <h2 className="font-serif text-[clamp(36px,5vw,56px)] font-normal leading-tight">
              Start with a <em className="text-orchid">question.</em>
            </h2>
            <div className="mt-8 flex flex-wrap justify-center gap-3">
              <Link href={ROUTES.signup} className="inline-flex h-10 items-center gap-2 rounded-full bg-primary px-5 text-sm font-medium text-primary-foreground hover:bg-primary/90">
                Get started <ArrowRight className="size-4" aria-hidden="true" />
              </Link>
              <a href="#how-it-works" className="inline-flex h-10 items-center gap-2 rounded-full border border-foreground/25 px-5 text-sm font-medium hover:bg-card">
                <Play className="size-4" aria-hidden="true" /> Learn more
              </a>
            </div>
          </section>

          <footer className="border-t border-border">
            <div className="mx-auto flex max-w-[1200px] flex-wrap items-center gap-x-7 gap-y-3 px-4 py-6 text-[13px] sm:px-6">
              <Wordmark size={20} />
              <span className="text-muted-foreground">A research engine for curious minds.</span>
              <nav aria-label="Footer" className="flex flex-wrap gap-5 sm:ml-auto">
                <a href="#how-it-works" className="text-muted-foreground hover:text-foreground">How it works</a>
                <a href="#sources" className="text-muted-foreground hover:text-foreground">Sources</a>
                <a href={`${API_BASE_URL}/docs`} target="_blank" rel="noopener noreferrer" className="text-muted-foreground hover:text-foreground">API docs</a>
                <a href="#self-hosting" className="text-muted-foreground hover:text-foreground">Self-hosting</a>
              </nav>
            </div>
          </footer>
        </>
      )}
    </div>
  );
}

function Feature({
  title,
  text,
  soon = false,
  children,
}: {
  title: string;
  text: string;
  soon?: boolean;
  children?: React.ReactNode;
}) {
  return (
    <article className="flex h-full flex-col gap-3.5 rounded-[20px] border border-border bg-surface-2 p-6">
      <div className="flex items-center gap-2">
        <h3 className="text-base font-semibold">{title}</h3>
        {soon && (
          <span className="ml-auto rounded-full bg-raised px-2 py-0.5 text-[10px] font-medium text-muted-foreground">Soon</span>
        )}
      </div>
      <p className="text-[13px] leading-relaxed text-muted-foreground">{text}</p>
      <div className="mt-auto">{children}</div>
    </article>
  );
}
