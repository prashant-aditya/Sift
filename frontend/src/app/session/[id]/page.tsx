"use client";

import { use, useCallback, useRef, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { ArrowLeft, MessageSquare, PanelRight } from "lucide-react";
import { formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Avatar, AvatarFallback, AvatarGroup, AvatarImage } from "@/components/ui/avatar";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { RunProgress } from "@/components/research/RunProgress";
import { ResearchErrorState } from "@/components/research/ResearchView";
import { ResearchStream } from "@/components/research/ResearchStream";
import { EvidencePanel } from "@/components/research/EvidencePanel";
import { FollowUpInput } from "@/components/research/FollowUpInput";
import { AgentThinking } from "@/components/agent/AgentThinking";
import { AgentTraceSheet } from "@/components/agent/AgentTraceSheet";
import { buildTraceFromEvents } from "@/lib/agent-trace";
import { useResearchDefaults } from "@/lib/preferences";
import { EmptyState } from "@/components/shared/EmptyState";
import { ExportMenu } from "@/components/shared/ExportMenu";
import { ShareDialog, type Collaborator } from "@/components/shared/ShareDialog";
import { useSessionDetail } from "@/hooks/useSessionDetail";
import { useAuth } from "@/hooks/useAuth";
import { shouldUseMock } from "@/lib/mock-sse";
import { useResearch } from "@/hooks/useResearch";
import { SOURCE_MAP, ROUTES } from "@/lib/constants";
import type { Turn } from "@/types/session";
import type { ReactNode } from "react";

function initialsFor(nameOrEmail?: string | null): string {
  const raw = (nameOrEmail ?? "").trim();
  if (!raw) return "U";
  const parts = raw.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  const left = raw.includes("@") ? raw.split("@")[0] : raw;
  return left.slice(0, 2).toUpperCase();
}

function SessionDetailSkeleton() {
  return (
    <div
      className="mx-auto max-w-[760px] space-y-6 px-5 py-8"
      aria-label="Loading session"
      role="status"
    >
      <div className="space-y-3">
        <Skeleton className="h-8 w-64" />
        <div className="flex gap-3">
          <Skeleton className="h-5 w-32" />
          <Skeleton className="h-5 w-24" />
          <Skeleton className="h-5 w-28" />
        </div>
      </div>

      <div className="space-y-8">
        {Array.from({ length: 2 }).map((_, i) => (
          <div key={i} className="space-y-4">
            <Skeleton className="h-6 w-3/4" />
            <div className="space-y-2">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-5/6" />
              <Skeleton className="h-4 w-4/6" />
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-3/4" />
            </div>
            <div className="flex gap-2">
              <Skeleton className="h-20 w-48 rounded-lg" />
              <Skeleton className="h-20 w-48 rounded-lg" />
            </div>
          </div>
        ))}
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  );
}

/** One saved question and its answer; markers select sources in the panel. */
function TurnView({
  turn,
  index,
  sessionId,
  selectedId,
  onCitation,
  onHighlight,
  onShowSources,
}: {
  turn: Turn;
  index: number;
  sessionId: string;
  selectedId: number | null;
  onCitation: (id: number) => void;
  /** A citation picked in the agent trace: highlight it, nothing more. */
  onHighlight: (id: number) => void;
  onShowSources: () => void;
}) {
  return (
    <section
      aria-labelledby={`turn-${turn.id}`}
      className="rounded-[16px] border border-border bg-surface-2 px-6 py-[22px]"
    >
      <p className="meta-label !text-[10px]">Question {index + 1}</p>
      <h2 id={`turn-${turn.id}`} className="mb-4 mt-1.5 font-serif text-[22px] font-normal leading-snug [overflow-wrap:anywhere]">
        {turn.query}
      </h2>
      <ResearchStream
        tokens={turn.answer}
        citations={turn.citations}
        isStreaming={false}
        live={false}
        label={`Answer to: ${turn.query}`}
        onCitationClick={onCitation}
        highlightedId={selectedId}
      />
      {(turn.citations.length > 0 || turn.has_trace) && (
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-border pt-3">
          {turn.has_trace && (
            <AgentTraceSheet
              sessionId={sessionId}
              turnId={turn.id}
              citations={turn.citations}
              onCitationClick={onHighlight}
              findCitation={(id) =>
                document.querySelector<HTMLElement>(
                  `section[aria-labelledby="turn-${turn.id}"] [data-citation-id="${id}"]`,
                )
              }
              question={turn.query}
            />
          )}
          {turn.citations.length > 0 && (
            <Button variant="ghost" size="sm" className="ml-auto text-orchid" onClick={onShowSources}>
              <PanelRight className="size-3.5" aria-hidden="true" />
              Sources ({turn.citations.length})
            </Button>
          )}
        </div>
      )}
    </section>
  );
}

function SessionMetadata({
  title,
  createdAt,
  queryCount,
  sourcesUsed,
  actions,
}: {
  title: string;
  createdAt: string;
  queryCount: number;
  sourcesUsed: string[];
  actions?: ReactNode;
}) {
  return (
    <header className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Link
          href={ROUTES.library}
          className="inline-flex items-center gap-1.5 rounded-md text-xs text-muted-foreground transition-colors hover:text-foreground"
        >
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          Library
        </Link>
        <span className="meta-label !text-[10px]">· {formatDate(createdAt, "MMM d, yyyy 'at' h:mm a")}</span>
        {actions ? <div className="ml-auto flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      <h1 className="font-serif text-[clamp(28px,4vw,40px)] font-normal leading-[1.1] [overflow-wrap:anywhere]">{title}</h1>
      <div className="flex flex-wrap items-center gap-2 text-[13px] text-muted-foreground">
        <span className="inline-flex items-center gap-1.5">
          <MessageSquare className="size-3.5" aria-hidden="true" />
          {queryCount} {queryCount === 1 ? "question" : "questions"}
        </span>
        {sourcesUsed.length > 0 && <span aria-hidden="true">·</span>}
        {sourcesUsed.map((src) => (
          <Badge key={src} variant="outline" className="h-5 rounded-full px-2 text-[11px] font-normal">
            {SOURCE_MAP[src]?.displayName ?? src}
          </Badge>
        ))}
      </div>
    </header>
  );
}

export default function SessionDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const searchParams = useSearchParams();
  const shareToken = searchParams.get("share");
  const { isAuthenticated } = useAuth();
  const mock = shouldUseMock();

  const { session, isLoading, error } = useSessionDetail(id, { shareToken });
  const role = session?.role ?? "owner";
  const signedIn = isAuthenticated || mock;
  const canFollowUp = signedIn && (role === "owner" || role === "editor");
  const research = useResearch();
  // Follow-ups run at the depth set in Settings → Research defaults.
  const { depth: followUpDepth } = useResearchDefaults();
  const bottomRef = useRef<HTMLDivElement>(null);
  const [collaborators, setCollaborators] = useState<Collaborator[]>([]);
  // Which answer the evidence panel shows (default: the latest), and the
  // source picked in it.
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [sheetOpen, setSheetOpen] = useState(false);
  // The citation picked in the follow-up's agent trace.
  const [followUpCitation, setFollowUpCitation] = useState<number | null>(null);
  const [followUpQuery, setFollowUpQuery] = useState("");

  const isFollowUpActive = research.phase !== "idle";
  const followUpSessionId = research.sessionId ?? id;

  const turns = useMemo(() => session?.turns ?? [], [session]);
  // A finished Deep follow-up: its own trace, for when nothing was saved.
  const followUpTrace = useMemo(
    () =>
      research.phase === "complete" && research.agentSummary
        ? buildTraceFromEvents(research.agentEvents, {
            sessionId: followUpSessionId,
            turnId: research.turnId,
            citations: research.citations,
            summary: research.agentSummary,
          })
        : null,
    [
      research.phase,
      research.agentSummary,
      research.agentEvents,
      research.turnId,
      research.citations,
      followUpSessionId,
    ],
  );
  const activeTurn = turns.find((t) => t.id === activeTurnId) ?? turns[turns.length - 1] ?? null;

  useEffect(() => {
    if (isFollowUpActive) {
      requestAnimationFrame(() => {
        bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
      });
    }
  }, [isFollowUpActive, research.tokens]);

  const handleFollowUp = useCallback(
    (query: string) => {
      setFollowUpCitation(null);
      setFollowUpQuery(query);
      research.startFollowUp(id, query, followUpDepth);
    },
    [id, research, followUpDepth],
  );

  const openSources = useCallback((turnId: string, citationId: number | null) => {
    setActiveTurnId(turnId);
    setSelectedId(citationId);
    if (typeof window !== "undefined" && !window.matchMedia("(min-width: 1280px)").matches) {
      setSheetOpen(true);
    }
  }, []);

  if (isLoading) {
    return <SessionDetailSkeleton />;
  }

  if (error || !session) {
    return (
      <div className="mx-auto max-w-lg px-4 py-24">
        <EmptyState
          icon={MessageSquare}
          title="Session not found"
          description={error ?? "The session you're looking for doesn't exist."}
          action={
            <Link href={ROUTES.home}>
              <Button variant="outline">Back to home</Button>
            </Link>
          }
        />
      </div>
    );
  }

  const panelSubtitle = activeTurn && turns.length > 1 ? `For: ${activeTurn.query}` : undefined;
  const panel = activeTurn && activeTurn.citations.length > 0 ? (
    <EvidencePanel
      citations={activeTurn.citations}
      selectedId={selectedId}
      onSelect={setSelectedId}
      answer={activeTurn.answer}
      subtitle={panelSubtitle}
    />
  ) : null;

  return (
    <div className="flex min-h-full items-stretch">
      <div className="min-w-0 flex-1 px-5 py-8 sm:px-[clamp(20px,4vw,56px)]">
        <div className="mx-auto flex max-w-[760px] flex-col gap-[18px]">
          <SessionMetadata
            title={session.title}
            createdAt={session.created_at}
            queryCount={session.query_count}
            sourcesUsed={session.sources_used}
            actions={
              <>
                {collaborators.length > 0 ? (
                  <AvatarGroup aria-label="Session collaborators">
                    {collaborators.slice(0, 3).map((c) => {
                      const label = c.name || c.email || c.id;
                      return (
                        <Avatar key={c.id} size="sm" aria-label={label}>
                          {c.avatar_url ? (
                            <AvatarImage src={c.avatar_url} alt={label} />
                          ) : null}
                          <AvatarFallback>{initialsFor(label)}</AvatarFallback>
                        </Avatar>
                      );
                    })}
                  </AvatarGroup>
                ) : null}
                {role !== "owner" ? (
                  <Badge variant="secondary" className="capitalize">
                    {signedIn ? `Shared with you · ${role}` : "Shared session"}
                  </Badge>
                ) : null}
                {signedIn ? (
                  <ExportMenu sessionId={session.id} sessionTitle={session.title} />
                ) : null}
                {signedIn && role === "owner" ? (
                  <ShareDialog
                    sessionId={session.id}
                    sessionTitle={session.title}
                    onCollaboratorsChange={setCollaborators}
                  />
                ) : null}
              </>
            }
          />

          {turns.map((turn, i) => (
            <TurnView
              key={turn.id}
              turn={turn}
              index={i}
              sessionId={session.id}
              selectedId={activeTurn?.id === turn.id ? selectedId : null}
              onCitation={(cid) => openSources(turn.id, cid)}
              onHighlight={(cid) => {
                setActiveTurnId(turn.id);
                setSelectedId(cid);
              }}
              onShowSources={() => openSources(turn.id, null)}
            />
          ))}

          {isFollowUpActive && (
            <div ref={bottomRef} className="flex flex-col gap-[18px]">
              <RunProgress
                phase={research.phase}
                sourceStatuses={research.sourceStatuses}
                subQueries={research.subQueries}
                isStreaming={research.isStreaming}
                hasAnswer={Boolean(research.tokens)}
              />
              <AgentThinking
                events={research.agentEvents}
                isStreaming={research.isStreaming}
                answering={["retrieving", "synthesizing", "complete"].includes(research.phase)}
                summary={research.agentSummary}
              />
              {research.phase === "error" && research.error && (
                <ResearchErrorState
                  error={research.error}
                  onRetry={followUpQuery ? () => handleFollowUp(followUpQuery) : undefined}
                />
              )}
              {research.tokens && (
                <article aria-label="Follow-up answer" className="rounded-[16px] border border-border bg-surface-2 px-6 py-[22px]">
                  <ResearchStream
                    tokens={research.tokens}
                    citations={research.citations}
                    isStreaming={research.isStreaming}
                    highlightedId={followUpCitation}
                  />
                  {followUpTrace && (
                    <div className="mt-4 flex border-t border-border pt-3">
                      <AgentTraceSheet
                        sessionId={followUpSessionId}
                        turnId={research.turnId}
                        fallback={followUpTrace}
                        citations={research.citations}
                        onCitationClick={setFollowUpCitation}
                        findCitation={(cid) =>
                          document.querySelector<HTMLElement>(
                            `article[aria-label="Follow-up answer"] [data-citation-id="${cid}"]`,
                          )
                        }
                        question={followUpQuery}
                      />
                    </div>
                  )}
                </article>
              )}
            </div>
          )}

          {canFollowUp ? (
            // A solid fade behind the bar, so the answer never shows through it.
            <div className="sticky bottom-0 z-10 bg-gradient-to-t from-background from-60% to-transparent pt-8 pb-4">
              <FollowUpInput
                sessionId={followUpSessionId}
                isStreaming={research.isStreaming}
                onSubmit={handleFollowUp}
                depth={followUpDepth}
              />
            </div>
          ) : (
            <div
              role="note"
              className="rounded-[16px] border border-dashed border-border px-4 py-3 text-sm text-muted-foreground"
            >
              {signedIn
                ? "You have view access to this session. Ask the owner for edit access to add follow-up questions."
                : "You're viewing a shared session. Sign in to add follow-up questions if the owner gave you edit access."}
            </div>
          )}
        </div>
      </div>

      {panel && (
        <aside
          aria-label="Evidence"
          className="sticky top-0 hidden h-[calc(100dvh-4rem)] w-[340px] shrink-0 self-start overflow-y-auto border-l border-border bg-background px-[18px] py-[22px] xl:block"
        >
          {panel}
        </aside>
      )}

      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetContent side="right" className="w-[360px] max-w-[92vw] overflow-y-auto bg-background p-5 sm:max-w-[360px]">
          <SheetHeader className="p-0">
            <SheetTitle>Sources</SheetTitle>
            <SheetDescription>
              {activeTurn ? `For: ${activeTurn.query}` : "Sources for this session"}
            </SheetDescription>
          </SheetHeader>
          {activeTurn && (
            <EvidencePanel
              hideHeading
              citations={activeTurn.citations}
              selectedId={selectedId}
              onSelect={setSelectedId}
              answer={activeTurn.answer}
            />
          )}
        </SheetContent>
      </Sheet>
    </div>
  );
}
