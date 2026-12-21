"use client";

import { useState, useCallback, useMemo } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  PanelRight,
  Plus,
  RefreshCw,
  SearchX,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { ResearchStream } from "./ResearchStream";
import { RunProgress } from "./RunProgress";
import { EvidencePanel } from "./EvidencePanel";
import { AgentThinking } from "@/components/agent/AgentThinking";
import { AgentTraceSheet } from "@/components/agent/AgentTraceSheet";
import { findCitationTarget } from "@/lib/agent-trace";
import { buildTraceFromEvents } from "@/lib/agent-trace";
import type { AgentEvent, AgentRunSummary } from "@/types/agent";
import type {
  Citation,
  ResearchDepth,
  ResearchPhase,
  SourceStatus,
} from "@/types/research";

interface ResearchViewProps {
  phase: ResearchPhase;
  tokens: string;
  citations: Citation[];
  sourceStatuses: SourceStatus[];
  isStreaming: boolean;
  error: string | null;
  onRetry?: () => void;
  subQueries?: string[];
  /** Deep research: the agent's live steps and, once done, its summary. */
  agentEvents?: AgentEvent[];
  agentSummary?: AgentRunSummary | null;
  /** The saved session and answer (signed in): the agent trace is loaded
   * from them; otherwise it is built from the live events. */
  sessionId?: string | null;
  turnId?: string | null;
  /** The question being researched, shown as the page title. */
  query?: string;
  depth?: ResearchDepth;
  onNewResearch?: () => void;
  /** Shown between the title and the progress card (earlier turns). */
  before?: React.ReactNode;
  /** Shown under the answer (sign-in prompt, follow-up input). */
  children?: React.ReactNode;
}

function ResearchSkeleton() {
  return (
    <div className="space-y-4" aria-label="Loading research results" role="status">
      <Skeleton className="h-5 w-48" />
      <div className="flex gap-2">
        {Array.from({ length: 4 }).map((_, i) => (
          <Skeleton key={i} className="h-7 w-24 rounded-full" />
        ))}
      </div>
      <div className="space-y-3">
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-5/6" />
        <Skeleton className="h-4 w-4/6" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-3/4" />
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  );
}

function NoResultsState({ onRetry }: { onRetry?: () => void }) {
  return (
    <EmptyState
      className="my-8"
      icon={SearchX}
      title="No results found"
      description="No sources returned results. Try a different query or adjust your source selection."
      action={
        onRetry ? (
          <Button variant="outline" onClick={onRetry} className="touch-target">
            <RefreshCw className="mr-2 size-4" aria-hidden="true" />
            Try again
          </Button>
        ) : undefined
      }
    />
  );
}

/** A failed run, with its details and an optional retry. Also used for
 * follow-ups on the session page. */
export function ResearchErrorState({
  error,
  onRetry,
}: {
  error: string;
  onRetry?: () => void;
}) {
  const [detailsOpen, setDetailsOpen] = useState(false);

  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center rounded-[16px] border border-border bg-surface-2 px-6 py-14 text-center"
    >
      <div className="mb-4 rounded-full bg-destructive/10 p-4">
        <AlertTriangle
          className="size-8 text-destructive"
          aria-hidden="true"
        />
      </div>
      <h2 className="text-lg font-semibold">Something went wrong</h2>
      <p className="mt-2 max-w-md text-sm text-muted-foreground">
        An error occurred while processing your research query. Please try
        again.
      </p>

      <Collapsible open={detailsOpen} onOpenChange={setDetailsOpen}>
        <CollapsibleTrigger
          className={cn(
            "mt-3 inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-xs text-muted-foreground",
            "hover:bg-accent hover:text-accent-foreground transition-colors motion-reduce:transition-none",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          )}
        >
          <ChevronDown
            className={cn(
              "size-3 transition-transform motion-reduce:transition-none",
              detailsOpen && "rotate-180",
            )}
            aria-hidden="true"
          />
          {detailsOpen ? "Hide" : "Show"} error details
        </CollapsibleTrigger>
        <CollapsibleContent>
          <pre className="mt-2 max-w-md overflow-x-auto rounded-lg border border-destructive/20 bg-destructive/5 p-3 text-left text-xs text-destructive">
            {error}
          </pre>
        </CollapsibleContent>
      </Collapsible>

      {onRetry && (
        <Button
          variant="outline"
          onClick={onRetry}
          className="mt-6 touch-target"
        >
          <RefreshCw className="mr-2 size-4" aria-hidden="true" />
          Try again
        </Button>
      )}
    </div>
  );
}

export function ResearchView({
  phase,
  tokens,
  citations,
  sourceStatuses,
  subQueries = [],
  agentEvents = [],
  agentSummary = null,
  sessionId = null,
  turnId = null,
  isStreaming,
  error,
  onRetry,
  query,
  depth,
  onNewResearch,
  before,
  children,
}: ResearchViewProps) {
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);

  const handleCitationClick = useCallback((id: number) => {
    setSelectedId(id);
    // Below 1280 px the evidence panel is a drawer: open it on the source.
    if (typeof window !== "undefined" && !window.matchMedia("(min-width: 1280px)").matches) {
      setSheetOpen(true);
    }
  }, []);

  // A trace picks a citation: highlight it in the answer (focus moves there).
  const highlightCitation = useCallback((id: number) => setSelectedId(id), []);

  const hasCitations = citations.length > 0;
  const isInitialLoading =
    (phase === "decomposing" || phase === "decomposed" || phase === "searching") &&
    !tokens;
  const isComplete = phase === "complete";
  const isError = phase === "error";
  const hasNoResults = isComplete && !tokens && citations.length === 0;

  // Deep research: the run's own trace, for when nothing was saved.
  const liveTrace = useMemo(
    () =>
      isComplete && agentSummary
        ? buildTraceFromEvents(agentEvents, { sessionId, turnId, citations, summary: agentSummary })
        : null,
    [isComplete, agentSummary, agentEvents, sessionId, turnId, citations],
  );
  const showTrace = Boolean(liveTrace || (isComplete && agentSummary && turnId));

  let body: React.ReactNode;
  if (isError && error) {
    body = <ResearchErrorState error={error} onRetry={onRetry} />;
  } else if (hasNoResults) {
    body = <NoResultsState onRetry={onRetry} />;
  } else if (isInitialLoading || !tokens) {
    body = (
      <div className="rounded-[16px] border border-border bg-surface-2 px-6 py-[22px]">
        <ResearchSkeleton />
      </div>
    );
  } else {
    body = (
      <article
        aria-label="Answer"
        className="rounded-[16px] border border-border bg-surface-2 px-6 py-[22px]"
      >
        <ResearchStream
          tokens={tokens}
          citations={citations}
          isStreaming={isStreaming}
          onCitationClick={handleCitationClick}
          highlightedId={selectedId}
        />
        {(hasCitations || showTrace) && (
          <div className={cn("mt-5 flex flex-wrap items-center gap-2 border-t border-border pt-4", !showTrace && "xl:hidden")}>
            {showTrace && (
              <AgentTraceSheet
                sessionId={sessionId}
                turnId={turnId}
                fallback={liveTrace}
                citations={citations}
                onCitationClick={highlightCitation}
                findCitation={(id) => findCitationTarget('article[aria-label="Answer"]', id)}
                question={query}
              />
            )}
            {hasCitations && (
              <Button variant="ghost" size="sm" className="ml-auto text-orchid xl:hidden" onClick={() => setSheetOpen(true)}>
                View all {citations.length} sources
                <ArrowRight className="size-3.5" aria-hidden="true" />
              </Button>
            )}
          </div>
        )}
      </article>
    );
  }

  return (
    <div className="flex min-h-full items-stretch">
      <div className="min-w-0 flex-1 px-5 py-8 sm:px-[clamp(20px,4vw,56px)]">
        <div className="mx-auto flex max-w-[760px] flex-col gap-[18px]">
          <div className="flex flex-wrap items-center gap-2">
            <span className="meta-label !text-[10px]">
              Research{depth ? ` · ${depth.charAt(0).toUpperCase()}${depth.slice(1)}` : ""}
            </span>
            <div className="ml-auto flex items-center gap-2">
              {hasCitations && (
                <Button variant="outline" size="sm" className="xl:hidden" onClick={() => setSheetOpen(true)}>
                  <PanelRight className="size-3.5" aria-hidden="true" />
                  Sources ({citations.length})
                </Button>
              )}
              {onNewResearch && (
                <Button variant="outline" size="sm" onClick={onNewResearch} disabled={isStreaming}>
                  <Plus className="size-3.5" aria-hidden="true" />
                  New research
                </Button>
              )}
            </div>
          </div>
          {query && (
            <h1 className="font-serif text-[clamp(28px,4vw,40px)] font-normal leading-[1.1] [overflow-wrap:anywhere]">
              {query}
            </h1>
          )}
          {before}
          <RunProgress
            phase={phase}
            sourceStatuses={sourceStatuses}
            subQueries={subQueries}
            isStreaming={isStreaming}
            hasAnswer={Boolean(tokens)}
          />
          <AgentThinking
            events={agentEvents}
            isStreaming={isStreaming}
            answering={phase === "retrieving" || phase === "synthesizing" || isComplete}
            summary={agentSummary}
          />
          {body}
          {children}
        </div>
      </div>

      {hasCitations && (
        <aside
          aria-label="Evidence"
          className="sticky top-0 hidden h-[calc(100dvh-4rem)] w-[340px] shrink-0 self-start overflow-y-auto border-l border-border bg-background px-[18px] py-[22px] xl:block"
        >
          <EvidencePanel
            citations={citations}
            sourceStatuses={sourceStatuses}
            selectedId={selectedId}
            onSelect={setSelectedId}
            answer={tokens}
          />
        </aside>
      )}

      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetContent side="right" className="w-[360px] max-w-[92vw] overflow-y-auto bg-background p-5 sm:max-w-[360px]">
          <SheetHeader className="p-0">
            <SheetTitle>Sources</SheetTitle>
            <SheetDescription>
              Sorted by relevance. Pick one to highlight where it is cited.
            </SheetDescription>
          </SheetHeader>
          <EvidencePanel
            hideHeading
            citations={citations}
            sourceStatuses={sourceStatuses}
            selectedId={selectedId}
            onSelect={setSelectedId}
            answer={tokens}
          />
        </SheetContent>
      </Sheet>
    </div>
  );
}
