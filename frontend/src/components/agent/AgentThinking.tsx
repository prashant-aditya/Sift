"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ChevronDown, Loader2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Switch } from "@/components/ui/switch";
import {
  agentActionLabel,
  agentConfig,
  describeLatestStep,
  describeRunSummary,
  formatConfidence,
  formatStepTime,
  groupAgentSteps,
  type AgentStepView,
} from "@/lib/agents";
import {
  saveShowAgentReasoning,
  useShowAgentReasoning,
} from "@/lib/preferences";
import { cn } from "@/lib/utils";
import type { AgentEvent, AgentRunSummary } from "@/types/agent";

interface AgentThinkingProps {
  events: AgentEvent[];
  isStreaming: boolean;
  /** The answer is being written (or done): a step without an action is
   * the agent deciding to answer. */
  answering?: boolean;
  /** From the `complete` event, once the run ends. */
  summary?: AgentRunSummary | null;
  className?: string;
}

const CoordinatorIcon = agentConfig("coordinator").icon;

/** Reasoning longer than this is clamped until the step is expanded. */
const CLAMP_AT = 140;

function stepDetails(step: AgentStepView): string[] {
  const out: string[] = [];
  const a = step.action;
  if (a?.agents?.length) {
    for (const d of a.agents) out.push(`${agentConfig(d.agent).label}: ${d.reason}`);
  }
  if (a?.claim) out.push(`Claim: ${a.claim}`);
  if (a?.from_agent) out.push(`From: ${agentConfig(a.from_agent).label} agent`);
  if (a?.topic) out.push(`Topic: ${a.topic}`);
  if (a?.queries?.length && a.action !== "expand") {
    out.push(`${a.queries.length === 1 ? "Query" : "Queries"}: ${a.queries.join(" · ")}`);
  }
  if (a?.sources?.length) out.push(`Sources: ${a.sources.join(", ")}`);
  if (step.gaps.length) out.push(`Still missing: ${step.gaps.join("; ")}`);
  return out;
}

function outcome(step: AgentStepView, finished: boolean): string | null {
  if (!step.action) return finished ? "Decided the evidence answers the question" : null;
  if (!step.result) return null;
  const secs = (step.result.durationMs / 1000).toFixed(1);
  const what = step.result.summary || `${step.result.resultsCount} results`;
  return `${what} · ${secs} s`;
}

function AgentStepRow({
  step,
  working,
  finished,
}: {
  step: AgentStepView;
  /** The step's action is still running. */
  working: boolean;
  /** The step ended (a later step exists, or the answer is being written). */
  finished: boolean;
}) {
  const [open, setOpen] = useState(false);
  const config = agentConfig(step.agent);
  const Icon = config.icon;
  const details = stepDetails(step);
  const result = outcome(step, finished);
  const expandable = step.reasoning.length > CLAMP_AT || details.length > 0;
  const action = step.action ? agentActionLabel(step.action.action) : finished ? agentActionLabel("synthesize") : "Thinking";

  return (
    <li
      className="flex gap-3 motion-safe:animate-in motion-safe:fade-in-0 motion-safe:slide-in-from-bottom-1 motion-safe:duration-300"
      data-agent={step.agent}
    >
      <span
        className={cn("mt-0.5 grid size-7 shrink-0 place-items-center rounded-full", config.iconClass)}
        aria-hidden="true"
      >
        <Icon className="size-3.5" />
      </span>
      <Collapsible open={open} onOpenChange={setOpen} className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Badge variant="outline" className={cn("h-5 px-1.5 text-[11px]", config.badgeClass)}>
            {config.label}
          </Badge>
          <span className="text-[13px] font-medium text-foreground">
            Step {step.iteration} · {action}
          </span>
          {working && (
            <Loader2
              className="size-3.5 animate-spin text-orchid motion-reduce:animate-none"
              aria-label="Working"
            />
          )}
          <time
            dateTime={new Date(step.at).toISOString()}
            className="ml-auto font-mono text-[11px] text-muted-foreground"
          >
            {formatStepTime(step.at)}
          </time>
        </div>
        {step.reasoning && (
          <p
            className={cn(
              "mt-1 text-[13px] leading-relaxed text-muted-foreground [overflow-wrap:anywhere]",
              !open && "line-clamp-2",
            )}
          >
            {step.reasoning}
          </p>
        )}
        {(result || step.confidence != null) && (
          <p className="mt-1 flex flex-wrap items-center gap-x-2 font-mono text-[11px] text-muted-foreground">
            {result && <span className="[overflow-wrap:anywhere]">{result}</span>}
            {step.confidence != null && (
              <span className="text-foreground">
                Confidence {formatConfidence(step.confidence)}
                {step.decision === "synthesize" ? " · ready to answer" : step.decision === "continue" ? " · keep researching" : ""}
              </span>
            )}
          </p>
        )}
        {expandable && (
          <>
            <CollapsibleContent>
              {details.length > 0 && (
                <ul className="mt-2 space-y-1 rounded-lg border border-border bg-surface-2 px-3 py-2 text-xs text-muted-foreground">
                  {details.map((d) => (
                    <li key={d} className="[overflow-wrap:anywhere]">
                      {d}
                    </li>
                  ))}
                </ul>
              )}
            </CollapsibleContent>
            <CollapsibleTrigger
              className="mt-1 inline-flex items-center gap-1 rounded-md px-1 py-0.5 text-xs text-orchid hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              aria-label={`${open ? "Hide" : "Show"} details for step ${step.iteration}`}
            >
              <ChevronDown
                className={cn("size-3 transition-transform motion-reduce:transition-none", open && "rotate-180")}
                aria-hidden="true"
              />
              {open ? "Less" : "Full reasoning"}
            </CollapsibleTrigger>
          </>
        )}
      </Collapsible>
    </li>
  );
}

/**
 * The research agent's reasoning, live. Collapsed by default behind a
 * "Show agent reasoning" switch (remembered in this browser); the header
 * line always says what the agent is doing. Renders nothing for runs
 * without an agent.
 */
export function AgentThinking({
  events,
  isStreaming,
  answering = false,
  summary,
  className,
}: AgentThinkingProps) {
  const saved = useShowAgentReasoning();
  const [override, setOverride] = useState<boolean | null>(null);
  const show = override ?? saved;
  const steps = useMemo(() => groupAgentSteps(events), [events]);
  const labelId = useId();
  const listRef = useRef<HTMLOListElement>(null);
  const stickToEnd = useRef(true);

  // Follow new steps while the reader is at the bottom of the list. Only
  // the list scrolls, never the page.
  useEffect(() => {
    if (!show || !isStreaming || !stickToEnd.current) return;
    const viewport = listRef.current?.closest<HTMLElement>(
      "[data-slot=scroll-area-viewport]",
    );
    if (viewport) viewport.scrollTop = viewport.scrollHeight;
  }, [show, isStreaming, steps]);

  if (steps.length === 0) return null;

  const latest = steps[steps.length - 1];
  const headline = summary ? describeRunSummary(summary) : describeLatestStep(latest, answering);

  const toggle = (value: boolean) => {
    setOverride(value);
    saveShowAgentReasoning(value);
  };

  return (
    <section
      aria-label="Agent reasoning"
      className={cn("rounded-[16px] border border-border bg-card px-5 py-3.5", className)}
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span
          className={cn("grid size-8 shrink-0 place-items-center rounded-full", agentConfig("coordinator").iconClass)}
          aria-hidden="true"
        >
          {isStreaming && !summary ? (
            <Loader2 className="size-4 animate-spin motion-reduce:animate-none" />
          ) : (
            <CoordinatorIcon className="size-4" />
          )}
        </span>
        {/* At least 12rem wide, so on phones the switch wraps below
            instead of squeezing the status line. */}
        <div className="min-w-[12rem] flex-1">
          <p className="text-[13px] font-medium">Research agent</p>
          <p className="truncate text-xs text-muted-foreground" data-testid="agent-headline">
            {headline}
          </p>
        </div>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
          <Switch checked={show} onCheckedChange={toggle} size="sm" aria-labelledby={labelId} />
          <span id={labelId}>Show agent reasoning</span>
        </label>
      </div>

      <Collapsible open={show}>
        <CollapsibleContent>
          <ScrollArea
            className="mt-3 [&_[data-slot=scroll-area-viewport]]:max-h-[420px]"
            onScrollCapture={(e) => {
              const el = e.target as HTMLElement;
              stickToEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
            }}
          >
            <ol ref={listRef} role="log" aria-label="Agent steps" className="flex flex-col gap-4 pr-3">
              {steps.map((step, i) => {
                const isLast = i === steps.length - 1;
                return (
                  <AgentStepRow
                    key={step.key}
                    step={step}
                    working={isLast && isStreaming && Boolean(step.action) && !step.result}
                    finished={!isLast || answering || Boolean(summary)}
                  />
                );
              })}
            </ol>
          </ScrollArea>
        </CollapsibleContent>
      </Collapsible>
    </section>
  );
}
