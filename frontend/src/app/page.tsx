"use client";

import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Landing } from "@/components/landing/Landing";
import { ResearchView } from "@/components/research/ResearchView";
import { FollowUpInput } from "@/components/research/FollowUpInput";
import { CitationCard } from "@/components/research/CitationCard";
import { SignInToSave } from "@/components/auth/SignInToSave";
import { useResearch } from "@/hooks/useResearch";
import { useAuth } from "@/hooks/useAuth";
import { useAnonymousSession } from "@/hooks/useAnonymousSession";
import { useSources } from "@/hooks/useSources";
import { ROUTES } from "@/lib/constants";
import { parseDepth, readResearchDefaults } from "@/lib/preferences";
import { useQuietSky } from "@/lib/sky-scene";
import { cn } from "@/lib/utils";
import type { ResearchDepth, Citation } from "@/types/research";
import type { ComponentPropsWithoutRef, ReactNode } from "react";
import { LazyMarkdown } from "@/components/research/LazyMarkdown";

interface CompletedTurn {
  id: string;
  query: string;
  answer: string;
  citations: Citation[];
}

function parseTurnCitations(
  text: string,
  citations: Citation[],
): ReactNode[] {
  const parts: ReactNode[] = [];
  const regex = /\[(\d+)\]/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parts.push(text.slice(lastIndex, match.index));
    }
    const citationId = parseInt(match[1], 10);
    const citation = citations.find((c) => c.id === citationId);
    parts.push(
      <span
        key={`cite-${match.index}`}
        className={cn(
          "mx-px inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-[5px] px-1 align-[2px] font-mono text-[10px]",
          "bg-primary/15 text-orchid",
        )}
        title={citation?.title}
        aria-label={`Citation ${citationId}`}
      >
        {citationId}
      </span>,
    );
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < text.length) {
    parts.push(text.slice(lastIndex));
  }

  return parts;
}

function processTurnChildren(
  children: ReactNode,
  citations: Citation[],
): ReactNode {
  if (!children) return children;
  if (typeof children === "string") {
    return parseTurnCitations(children, citations);
  }
  if (Array.isArray(children)) {
    return children.map((child, i) => {
      if (typeof child === "string") {
        const parsed = parseTurnCitations(child, citations);
        return parsed.length === 1 ? parsed[0] : <span key={i}>{parsed}</span>;
      }
      return child;
    });
  }
  return children;
}

function buildTurnComponents(citations: Citation[]) {
  return {
    p: ({ children, ...props }: ComponentPropsWithoutRef<"p">) => (
      <p className="mb-3 text-[15px] leading-[1.7] text-foreground/85" {...props}>
        {processTurnChildren(children, citations)}
      </p>
    ),
    li: ({ children, ...props }: ComponentPropsWithoutRef<"li">) => (
      <li className="text-[15px] leading-[1.7] text-foreground/85" {...props}>
        {processTurnChildren(children, citations)}
      </li>
    ),
    a: ({ children, href, ...props }: ComponentPropsWithoutRef<"a">) => (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-orchid underline underline-offset-4 hover:text-foreground"
        {...props}
      >
        {children}
      </a>
    ),
  };
}

function PastTurnView({ turn }: { turn: CompletedTurn }) {
  const components = buildTurnComponents(turn.citations);

  return (
    <div className="space-y-3 rounded-[16px] border border-border bg-surface-2 px-6 py-5">
      <h2 className="font-serif text-xl font-normal leading-snug">{turn.query}</h2>

      <article aria-label={`Answer to: ${turn.query}`}>
        <LazyMarkdown components={components}>{turn.answer}</LazyMarkdown>
      </article>

      {turn.citations.length > 0 && (
        <div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {turn.citations.map((c) => (
              <CitationCard key={c.id} citation={c} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * "Research now" on a suggestion opens `/?suggestion=<id>&q=<question>`:
 * run it once, and drop the parameters so a reload doesn't run it again.
 */
function SuggestionLauncher({
  ready,
  onLaunch,
}: {
  ready: boolean;
  onLaunch: (id: string, query: string) => void;
}) {
  const params = useSearchParams();
  const id = params.get("suggestion");
  const query = params.get("q")?.trim();
  const launched = useRef<string | null>(null);

  useEffect(() => {
    if (!ready || !id || !query || launched.current === id) return;
    launched.current = id;
    window.history.replaceState(null, "", ROUTES.home);
    onLaunch(id, query);
  }, [ready, id, query, onLaunch]);

  return null;
}

interface ComposerLink {
  depth?: ResearchDepth;
  query?: string;
}

/**
 * `/?depth=deep&q=<question>` (from the AI Agents page) fills in the composer
 * without starting anything. A suggestion link is SuggestionLauncher's.
 */
function ComposerLinkReader({ onLink }: { onLink: (link: ComposerLink) => void }) {
  const params = useSearchParams();
  const depth = parseDepth(params.get("depth"));
  const query = params.has("suggestion") ? "" : (params.get("q")?.trim().slice(0, 2000) ?? "");

  useEffect(() => {
    if (depth || query) onLink({ depth, query });
  }, [depth, query, onLink]);

  return null;
}

export default function HomePage() {
  const {
    phase,
    tokens,
    citations,
    sourceStatuses,
    sessionId,
    isStreaming,
    error,
    subQueries,
    agentEvents,
    agentSummary,
    turnId,
    startResearch,
    startFollowUp,
    startSuggestion,
    reset,
  } = useResearch();

  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const router = useRouter();
  const { sources, isLoading: sourcesLoading } = useSources();
  const { saveSession, addTurnToSession } = useAnonymousSession();

  const isActive = phase !== "idle";
  const isComplete = phase === "complete";
  const resultsRef = useRef<HTMLDivElement>(null);

  const [currentQuery, setCurrentQuery] = useState("");
  const [link, setLink] = useState<ComposerLink>({});
  const [currentDepth, setCurrentDepth] = useState<ResearchDepth>("standard");
  const [pastTurns, setPastTurns] = useState<CompletedTurn[]>([]);
  const turnCounter = useRef(0);
  const anonSessionIdRef = useRef<string | null>(null);
  const savedTurnRef = useRef(false);

  // Calm the background while there is an answer to read.
  useQuietSky(isActive);

  // Entering the workspace: start at the top of it.
  useEffect(() => {
    if (isActive && pastTurns.length === 0) {
      requestAnimationFrame(() => {
        resultsRef.current?.scrollIntoView({ block: "start" });
      });
    }
  }, [isActive, pastTurns.length]);

  useEffect(() => {
    if (!isAuthenticated && isComplete && tokens && currentQuery && !savedTurnRef.current) {
      savedTurnRef.current = true;
      if (anonSessionIdRef.current) {
        addTurnToSession(anonSessionIdRef.current, currentQuery, tokens, citations);
      } else {
        anonSessionIdRef.current = saveSession(currentQuery, tokens, citations);
      }
    }
  }, [isAuthenticated, isComplete, tokens, currentQuery, citations, saveSession, addTurnToSession]);

  // Signed in: the backend saved the new session. Say so once per research
  // (not after each follow-up), with a way to open it.
  const announcedSessionRef = useRef<string | null>(null);
  useEffect(() => {
    if (!isAuthenticated || !isComplete || !sessionId || pastTurns.length > 0) return;
    if (announcedSessionRef.current === sessionId) return;
    announcedSessionRef.current = sessionId;
    toast.success("Saved to your library", {
      action: { label: "Open", onClick: () => router.push(ROUTES.session(sessionId)) },
    });
  }, [isAuthenticated, isComplete, sessionId, pastTurns.length, router]);

  const handleSubmit = useCallback(
    (query: string, sources: string[], depth: ResearchDepth) => {
      setPastTurns([]);
      turnCounter.current = 0;
      anonSessionIdRef.current = null;
      savedTurnRef.current = false;
      setLink({});
      setCurrentQuery(query);
      setCurrentDepth(depth);
      startResearch(query, sources, depth);
    },
    [startResearch],
  );

  // A suggestion runs with the saved research defaults (Settings).
  const handleSuggestion = useCallback(
    (id: string, query: string) => {
      const defaults = readResearchDefaults();
      const available = sources.filter((s) => s.available !== false).map((s) => s.name);
      const chosen = available.filter((name) => !defaults.deselected.includes(name));
      const selected = chosen.length > 0 ? chosen : available;

      setPastTurns([]);
      turnCounter.current = 0;
      anonSessionIdRef.current = null;
      savedTurnRef.current = false;
      setCurrentQuery(query);
      setCurrentDepth(defaults.depth);
      if (isAuthenticated) startSuggestion(id, selected, defaults.depth);
      // A suggestion link opened signed out: plain research on the question.
      else startResearch(query, selected, defaults.depth);
    },
    [sources, isAuthenticated, startSuggestion, startResearch],
  );

  const handleFollowUp = useCallback(
    (query: string) => {
      if (!sessionId) return;

      setPastTurns((prev) => [
        ...prev,
        {
          id: `turn-${++turnCounter.current}`,
          query: currentQuery,
          answer: tokens,
          citations,
        },
      ]);

      savedTurnRef.current = false;
      setCurrentQuery(query);
      startFollowUp(sessionId, query, currentDepth);
    },
    [sessionId, currentQuery, currentDepth, tokens, citations, startFollowUp],
  );

  const handleRetry = useCallback(() => {
    setPastTurns([]);
    setCurrentQuery("");
    turnCounter.current = 0;
    anonSessionIdRef.current = null;
    savedTurnRef.current = false;
    reset();
  }, [reset]);

  // Same place in both layouts, so it stays mounted when research starts.
  const launcher = (
    <Suspense fallback={null}>
      <SuggestionLauncher ready={!authLoading && !sourcesLoading} onLaunch={handleSuggestion} />
      <ComposerLinkReader onLink={setLink} />
    </Suspense>
  );

  if (!isActive) {
    return (
      <>
        {launcher}
        <Landing
          isStreaming={isStreaming}
          onSubmit={handleSubmit}
          signedIn={isAuthenticated}
          linkedQuery={link.query}
          linkedDepth={link.depth}
        />
      </>
    );
  }

  return (
    <>
      {launcher}
      <div ref={resultsRef} className="min-h-full">
        <ResearchView
          phase={phase}
          tokens={tokens}
          citations={citations}
          sourceStatuses={sourceStatuses}
          subQueries={subQueries}
          agentEvents={agentEvents}
          agentSummary={agentSummary}
          sessionId={sessionId}
          turnId={turnId}
          isStreaming={isStreaming}
          error={error}
          onRetry={handleRetry}
          query={currentQuery}
          depth={currentDepth}
          onNewResearch={handleRetry}
          before={
            pastTurns.length > 0 ? (
              <div className="space-y-4">
                {pastTurns.map((turn) => (
                  <PastTurnView key={turn.id} turn={turn} />
                ))}
              </div>
            ) : null
          }
        >
          {isComplete && (
            <div className="space-y-4">
              {!isAuthenticated && (
                <div className="flex flex-wrap items-center justify-center gap-3 rounded-[16px] border border-dashed border-border px-4 py-3">
                  <p className="text-sm text-muted-foreground">
                    Sign in to save this research and come back to it later.
                  </p>
                  <SignInToSave />
                </div>
              )}
              {sessionId && (
                <FollowUpInput
                  sessionId={sessionId}
                  isStreaming={isStreaming}
                  onSubmit={handleFollowUp}
                  depth={currentDepth}
                />
              )}
            </div>
          )}
        </ResearchView>
      </div>
    </>
  );
}
