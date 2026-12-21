"use client";

import { useEffect, useState } from "react";
import {
  CircleCheck,
  CircleDashed,
  History,
  Loader2,
  TriangleAlert,
} from "lucide-react";

import { PhaseIndicator } from "./PhaseIndicator";
import { sourceStatusLabel } from "./SourceIndicator";
import { cn } from "@/lib/utils";
import type { ResearchPhase, SourceStatus } from "@/types/research";

type StepState = "done" | "active" | "queued" | "warn";

const ORDER: ResearchPhase[] = [
  "planning",
  "decomposing",
  "decomposed",
  "searching",
  "processing",
  "storing",
  "retrieving",
  "synthesizing",
  "complete",
];

function reached(phase: ResearchPhase, target: ResearchPhase) {
  if (phase === "cached") return target !== "synthesizing" && target !== "complete";
  return ORDER.indexOf(phase) >= ORDER.indexOf(target);
}

function StepIcon({ state }: { state: StepState }) {
  if (state === "done") return <CircleCheck className="size-4 shrink-0 text-success" aria-hidden="true" />;
  if (state === "active")
    return <Loader2 className="size-4 shrink-0 animate-spin text-orchid motion-reduce:animate-none" aria-hidden="true" />;
  if (state === "warn") return <TriangleAlert className="size-4 shrink-0 text-warning" aria-hidden="true" />;
  return <CircleDashed className="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />;
}

function Step({ state, children, meta }: { state: StepState; children: React.ReactNode; meta?: string }) {
  return (
    <li className={cn("flex items-start gap-2.5 text-[13px]", state === "queued" ? "text-muted-foreground" : "text-foreground")}>
      <span className="mt-px">
        <StepIcon state={state} />
      </span>
      <span className="min-w-0 flex-1">{children}</span>
      {meta && <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{meta}</span>}
    </li>
  );
}

function formatElapsed(ms: number) {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function sourceStep(source: SourceStatus): { state: StepState; text: string; meta?: string } {
  switch (source.status) {
    case "done":
      return {
        state: "done",
        text: `Searched ${source.displayName}`,
        meta: [
          `${source.resultsCount ?? 0} results`,
          source.latencyMs != null ? `${(source.latencyMs / 1000).toFixed(1)} s` : null,
        ]
          .filter(Boolean)
          .join(" · "),
      };
    case "searching":
      return { state: "active", text: `Searching ${source.displayName}` };
    case "waiting":
      return { state: "queued", text: `${source.displayName}, waiting` };
    case "cached":
      return { state: "done", text: `${source.displayName}, reused from a recent answer` };
    case "skipped":
      return { state: "queued", text: `${source.displayName} wasn't searched` };
    default:
      return { state: "warn", text: `${source.displayName} failed`, meta: undefined };
  }
}

interface RunProgressProps {
  phase: ResearchPhase;
  sourceStatuses: SourceStatus[];
  subQueries: string[];
  isStreaming: boolean;
  hasAnswer: boolean;
}

/**
 * The run timeline: what the pipeline is doing now, each step it has
 * finished, and every source's result. Failed sources stay visible with
 * their reason, so a partial answer is explained.
 */
export function RunProgress({ phase, sourceStatuses, subQueries, isStreaming, hasAnswer }: RunProgressProps) {
  const [startedAt] = useState(() => Date.now());
  const [now, setNow] = useState(startedAt);

  // Tick once a second while the run streams; the clock stops with it.
  useEffect(() => {
    if (!isStreaming) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [isStreaming]);

  const total = sourceStatuses.length;
  const settled = sourceStatuses.filter((s) => !["waiting", "searching"].includes(s.status)).length;
  const done = phase === "complete";

  let progress = 5;
  if (reached(phase, "decomposed")) progress = 14;
  if (reached(phase, "searching")) progress = 14 + Math.round((total ? settled / total : 0) * 46);
  if (reached(phase, "processing")) progress = Math.max(progress, 64);
  if (reached(phase, "retrieving")) progress = Math.max(progress, 74);
  if (phase === "synthesizing") progress = hasAnswer ? 88 : 82;
  if (phase === "cached") progress = 90;
  if (done) progress = 100;

  const elapsed = formatElapsed(now - startedAt);
  const planned = reached(phase, "decomposed") || phase === "cached";

  return (
    <section
      aria-label="Research progress"
      className="rounded-[16px] border border-border bg-card px-5 py-[18px]"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        {/* One live region for the whole run: each phase, then "Answer ready". */}
        <div role="status" aria-live="polite" aria-atomic="true">
          {done ? (
            <p className="flex items-center gap-2 text-sm font-medium text-success">
              <CircleCheck className="size-4" aria-hidden="true" />
              Answer ready
            </p>
          ) : (
            <PhaseIndicator phase={phase} announce={false} />
          )}
        </div>
        <span className="ml-auto font-mono text-[11px] text-muted-foreground">
          {total > 0 && `${settled} / ${total} sources · `}
          {elapsed}
        </span>
      </div>

      <div
        role="progressbar"
        aria-label="Research progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={progress}
        className="mb-4 mt-3 h-1 overflow-hidden rounded-full bg-raised"
      >
        <span
          className="block h-full rounded-full bg-gradient-to-r from-primary to-orchid transition-[width] duration-500 motion-reduce:transition-none"
          style={{ width: `${progress}%` }}
        />
      </div>

      <ol className="flex flex-col gap-2.5">
        {phase === "cached" ? (
          <Step state="done">Found a recent answer to this question, so nothing was searched again</Step>
        ) : (
          <>
            <Step state={planned ? "done" : "active"}>
              {planned
                ? subQueries.length > 0
                  ? `Broke the question into ${subQueries.length} focused ${subQueries.length === 1 ? "search" : "searches"}`
                  : "Planned the searches"
                : "Breaking the question into focused searches"}
            </Step>
            {subQueries.length > 0 && (
              <li className="flex flex-wrap gap-1.5 pl-[26px]" aria-label="Focused searches">
                {subQueries.map((q) => (
                  <span key={q} className="rounded-md border border-border bg-surface-2 px-2 py-0.5 font-mono text-[11px] text-muted-foreground">
                    {q}
                  </span>
                ))}
              </li>
            )}
          </>
        )}

        {total > 0 && (
          <li>
            <ul role="group" aria-label="Source search statuses" aria-live="polite" className="flex flex-col gap-2.5">
              {sourceStatuses.map((s) => {
                const step = sourceStep(s);
                return (
                  <li
                    key={s.name}
                    role="status"
                    aria-label={`${s.displayName}: ${sourceStatusLabel(s)}`}
                    className={cn(
                      "flex items-start gap-2.5 text-[13px]",
                      step.state === "queued" ? "text-muted-foreground" : "text-foreground",
                    )}
                  >
                    <span className="mt-px">
                      {s.status === "cached" ? (
                        <History className="size-4 text-success" aria-hidden="true" />
                      ) : (
                        <StepIcon state={step.state} />
                      )}
                    </span>
                    <span className="min-w-0 flex-1">
                      {step.text}
                      {s.status === "error" && s.error && (
                        <span className="block text-xs text-muted-foreground">{s.error}</span>
                      )}
                    </span>
                    {step.meta && <span className="shrink-0 font-mono text-[11px] text-muted-foreground">{step.meta}</span>}
                  </li>
                );
              })}
            </ul>
          </li>
        )}

        {phase !== "cached" && (
          <>
            <Step state={reached(phase, "synthesizing") ? "done" : reached(phase, "processing") ? "active" : "queued"}>
              {reached(phase, "synthesizing") ? "Compared the passages and ranked the evidence" : "Compare passages and rank the evidence"}
            </Step>
            <Step state={done ? "done" : phase === "synthesizing" ? "active" : "queued"}>
              {done ? "Wrote the answer with citations" : "Write the answer with citations"}
            </Step>
          </>
        )}
      </ol>
    </section>
  );
}
