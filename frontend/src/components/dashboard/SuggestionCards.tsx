"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { ArrowRight, ExternalLink, Lightbulb, RefreshCw, RotateCcw, X } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/shared/EmptyState";
import { DashboardCard } from "@/components/dashboard/StatTile";
import { useSuggestions } from "@/hooks/useSuggestions";
import { SUGGESTIONS_ANCHOR, suggestionHref, suggestionType } from "@/lib/suggestions";
import { cn } from "@/lib/utils";
import type { Suggestion } from "@/types/suggestion";

function SuggestionCard({
  suggestion,
  onDismiss,
}: {
  suggestion: Suggestion;
  onDismiss: (id: string) => void;
}) {
  const { label, icon: Icon } = suggestionType(suggestion.type);
  const titleId = `suggestion-${suggestion.id}`;
  return (
    <li
      aria-labelledby={titleId}
      data-spotlight
      className="flex min-w-0 flex-col gap-2.5 rounded-[14px] border bg-surface-2 p-4"
      data-suggestion-type={suggestion.type}
    >
      <div className="flex items-center gap-2">
        <span
          className="inline-flex size-7 shrink-0 items-center justify-center rounded-[8px] bg-raised"
          aria-hidden="true"
        >
          <Icon className="size-4 text-orchid" strokeWidth={1.75} />
        </span>
        <span className="meta-label">{label}</span>
      </div>
      <h3 id={titleId} className="text-[15px] font-medium leading-snug break-words">
        {suggestion.title}
      </h3>
      <p className="text-sm leading-relaxed text-muted-foreground">{suggestion.reasoning}</p>
      <p className="rounded-[10px] border-l-2 border-primary/60 bg-raised/60 px-3 py-2 text-[13px] leading-relaxed text-foreground/85 break-words">
        <span className="sr-only">Suggested question: </span>
        {suggestion.suggested_query}
      </p>
      {suggestion.source_url && (
        <a
          href={suggestion.source_url}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex w-fit items-center gap-1 rounded-sm text-xs text-orchid underline-offset-4 hover:underline"
        >
          Read the story
          <ExternalLink className="size-3" aria-hidden="true" />
          <span className="sr-only">(opens in a new tab)</span>
        </a>
      )}
      <div className="mt-auto flex flex-wrap items-center gap-2 pt-1.5">
        {/* A real link (not a button role): it opens the home page and runs the research. */}
        <Link href={suggestionHref(suggestion)} className={buttonVariants()}>
          Research now
          <ArrowRight aria-hidden="true" data-icon="inline-end" />
        </Link>
        <Button
          variant="ghost"
          onClick={() => onDismiss(suggestion.id)}
          aria-label={`Dismiss: ${suggestion.title}`}
        >
          <X aria-hidden="true" data-icon="inline-start" />
          Dismiss
        </Button>
      </div>
    </li>
  );
}

/**
 * Research the proactive agent suggests from the knowledge graph (Day 27).
 * "Research now" opens the home page, which runs the suggestion and streams
 * the answer.
 */
export function SuggestionCards() {
  const { status, suggestions, error, isRefreshing, reload, refresh, dismiss } = useSuggestions();
  const listRef = useRef<HTMLUListElement>(null);
  const checkNowRef = useRef<HTMLButtonElement>(null);
  // Where the dismissed card was: its button disappears with it, so focus
  // moves to the card that takes its place (or "Check now" when none are left).
  const dismissedAt = useRef<number | null>(null);

  const onDismiss = (id: string) => {
    dismissedAt.current = suggestions.findIndex((s) => s.id === id);
    void dismiss(id);
  };

  useEffect(() => {
    const index = dismissedAt.current;
    if (index === null) return;
    dismissedAt.current = null;
    const cards = listRef.current?.querySelectorAll<HTMLElement>(":scope > li") ?? [];
    const card = cards[Math.min(index, cards.length - 1)];
    (card?.querySelector<HTMLElement>("a, button") ?? checkNowRef.current)?.focus();
  }, [suggestions]);

  // The bell links to #suggestions; this section appears after analytics load.
  useEffect(() => {
    if (status !== "success" || window.location.hash !== `#${SUGGESTIONS_ANCHOR}`) return;
    document.getElementById(SUGGESTIONS_ANCHOR)?.scrollIntoView({ block: "start" });
  }, [status]);

  return (
    <div id={SUGGESTIONS_ANCHOR} className="scroll-mt-20">
      <DashboardCard
        title="Suggested research"
        meta="From your knowledge graph"
        action={
          <Button
            ref={checkNowRef}
            variant="ghost"
            size="sm"
            onClick={() => void refresh()}
            disabled={isRefreshing || status === "loading"}
            aria-busy={isRefreshing || undefined}
          >
            <RefreshCw
              aria-hidden="true"
              data-icon="inline-start"
              className={cn(isRefreshing && "motion-safe:animate-spin")}
            />
            {isRefreshing ? "Checking…" : "Check now"}
          </Button>
        }
      >
        {status === "loading" ? (
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3" aria-busy="true">
            {Array.from({ length: 3 }, (_, i) => (
              <Skeleton key={i} className="h-[220px] rounded-[14px]" />
            ))}
          </div>
        ) : status === "error" ? (
          <EmptyState
            compact
            icon={Lightbulb}
            title="Couldn't load suggestions"
            description={error ?? undefined}
            action={
              <Button variant="outline" onClick={() => void reload()}>
                <RotateCcw aria-hidden="true" />
                Retry
              </Button>
            }
          />
        ) : suggestions.length === 0 ? (
          <EmptyState
            compact
            icon={Lightbulb}
            title="No suggestions right now"
            description="Every Monday Sift looks through your knowledge graph for gaps, topics that may be out of date, comparisons you haven't made and your topics in the news."
          />
        ) : (
          <ul ref={listRef} className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
            {suggestions.map((s) => (
              <SuggestionCard key={s.id} suggestion={s} onDismiss={onDismiss} />
            ))}
          </ul>
        )}
      </DashboardCard>
    </div>
  );
}
