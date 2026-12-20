"use client";

import { useRef, useState } from "react";
import { RefreshCw, Workflow } from "lucide-react";

import { AgentTrace } from "@/components/agent/AgentTrace";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgentTrace } from "@/hooks/useAgentTrace";
import { cn } from "@/lib/utils";
import type { TurnTrace } from "@/types/agent";
import type { Citation } from "@/types/research";

interface AgentTraceSheetProps {
  sessionId?: string | null;
  /** The saved answer; its trace is loaded when the sheet opens. */
  turnId?: string | null;
  /** The live run's trace, shown when nothing was saved. */
  fallback?: TurnTrace | null;
  citations?: Citation[];
  /** A citation was picked in the trace: highlight it. The sheet closes
   * and focus moves to the citation's marker in the answer. */
  onCitationClick?: (id: number) => void;
  /** Finds a citation's marker in this answer (default: the first on the page). */
  findCitation?: (id: number) => HTMLElement | null;
  /** The question, shown under the sheet's title. */
  question?: string;
  className?: string;
}

function defaultFindCitation(id: number): HTMLElement | null {
  return document.querySelector<HTMLElement>(`[data-citation-id="${id}"]`);
}

function TraceSkeleton() {
  return (
    <div className="space-y-3" role="status" aria-label="Loading agent trace">
      <Skeleton className="h-4 w-40" />
      <Skeleton className="h-28 w-full rounded-[16px]" />
      <Skeleton className="h-40 w-full rounded-[16px]" />
      <span className="sr-only">Loading...</span>
    </div>
  );
}

/**
 * "View agent trace": opens the answer's agent trace in a side sheet. Show
 * it only for answers that have one (Deep research).
 */
export function AgentTraceSheet({
  sessionId,
  turnId,
  fallback = null,
  citations = [],
  onCitationClick,
  question,
  className,
  findCitation = defaultFindCitation,
}: AgentTraceSheetProps) {
  const [open, setOpen] = useState(false);
  const picked = useRef<number | null>(null);
  const { trace, isLoading, error, retry } = useAgentTrace({
    enabled: open,
    sessionId,
    turnId,
    fallback,
  });

  const pick = onCitationClick
    ? (id: number) => {
        picked.current = id;
        onCitationClick(id);
        setOpen(false);
      }
    : undefined;

  // On close, focus goes back to the button, or to the picked citation.
  const finalFocus = () => {
    const id = picked.current;
    picked.current = null;
    if (id == null) return true;
    const marker = findCitation(id);
    if (!marker) return true;
    marker.scrollIntoView({ block: "center" });
    return marker;
  };

  let body: React.ReactNode;
  if (isLoading) {
    body = <TraceSkeleton />;
  } else if (error) {
    body = (
      <EmptyState
        icon={Workflow}
        title="Couldn't load the agent trace"
        description={error}
        action={
          <Button variant="outline" size="sm" onClick={retry}>
            <RefreshCw className="size-3.5" aria-hidden="true" />
            Try again
          </Button>
        }
      />
    );
  } else if (!trace) {
    body = (
      <EmptyState
        icon={Workflow}
        title="No agent trace for this answer"
        description="Traces are saved for Deep research. This answer came from Quick or Standard research, or was saved before traces were added."
      />
    );
  } else {
    body = <AgentTrace trace={trace} citations={citations} onCitationClick={pick} />;
  }

  return (
    <>
      <Button
        variant="outline"
        size="sm"
        className={cn("gap-1.5", className)}
        onClick={() => setOpen(true)}
        aria-haspopup="dialog"
      >
        <Workflow className="size-3.5" aria-hidden="true" />
        View agent trace
      </Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent
          side="right"
          finalFocus={finalFocus}
          // The sheet sets its width per side; override it the same way.
          className="overflow-y-auto bg-background p-5 data-[side=right]:w-[520px] data-[side=right]:max-w-[94vw] data-[side=right]:sm:max-w-[520px]"
        >
          <SheetHeader className="p-0">
            <SheetTitle>Agent trace</SheetTitle>
            <SheetDescription className="[overflow-wrap:anywhere]">
              {question ? `How the agents researched: ${question}` : "How the agents researched this answer."}
            </SheetDescription>
          </SheetHeader>
          {body}
        </SheetContent>
      </Sheet>
    </>
  );
}
