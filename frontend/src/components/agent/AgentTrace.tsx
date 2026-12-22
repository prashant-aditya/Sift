"use client";

import { useState } from "react";
import { AlertTriangle, ChevronDown, CornerDownRight, Workflow } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  agentActionLabel,
  agentConfig,
  formatConfidence,
  formatDuration,
  listAgents,
  questionKindLabel,
} from "@/lib/agents";
import { traceStepCount } from "@/lib/agent-trace";
import { cn } from "@/lib/utils";
import type {
  AgentTraceIteration,
  AgentTraceRun,
  TurnTrace,
} from "@/types/agent";
import type { Citation } from "@/types/research";

interface AgentTraceProps {
  trace: TurnTrace;
  /** The answer's citations: chips show their titles. */
  citations?: Citation[];
  /** A step's citation chip was picked: highlight it in the answer. */
  onCitationClick?: (id: number) => void;
  className?: string;
}

/** Reasoning longer than this is clamped until the step is expanded. */
const CLAMP_AT = 160;

function asStrings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : [];
}

/** The step's inputs, as readable lines. */
function paramLines(iteration: AgentTraceIteration): string[] {
  const p = iteration.action.params ?? {};
  const out: string[] = [];
  const queries = asStrings(p.queries);
  if (queries.length) out.push(`${queries.length === 1 ? "Query" : "Queries"}: ${queries.join(" · ")}`);
  if (typeof p.query === "string" && p.query) out.push(`Query: ${p.query}`);
  if (typeof p.claim === "string" && p.claim) out.push(`Claim: ${p.claim}`);
  if (typeof p.from_agent === "string" && p.from_agent) {
    out.push(`From: ${agentConfig(p.from_agent).label} agent`);
  }
  if (typeof p.topic === "string" && p.topic) out.push(`Topic: ${p.topic}`);
  const sources = asStrings(p.sources);
  if (sources.length) out.push(`Sources: ${sources.join(", ")}`);
  return out;
}

function ConfidenceChange({ before, after }: { before: number; after: number }) {
  const delta = Math.round((after - before) * 100);
  return (
    <span
      className="inline-flex items-center gap-1 font-mono text-[11px] text-muted-foreground"
      aria-label={`Confidence ${formatConfidence(before)} to ${formatConfidence(after)}`}
    >
      <span>{formatConfidence(before)}</span>
      <span aria-hidden="true">→</span>
      <span className="text-foreground">{formatConfidence(after)}</span>
      {delta !== 0 && (
        <span
          className={cn(
            "rounded px-1",
            delta > 0
              ? "bg-green-500/15 text-green-800 dark:text-green-200"
              : "bg-amber-500/15 text-amber-800 dark:text-amber-200",
          )}
        >
          {delta > 0 ? "+" : ""}
          {delta}
        </span>
      )}
    </span>
  );
}

function CitationChips({
  ids,
  citations,
  onCitationClick,
}: {
  ids: number[];
  citations: Citation[];
  onCitationClick?: (id: number) => void;
}) {
  const known = ids
    .map((id) => citations.find((c) => c.id === id))
    .filter((c): c is Citation => Boolean(c));
  if (known.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-muted-foreground">Cited in the answer:</span>
      {known.map((c) => (
        <button
          key={c.id}
          type="button"
          onClick={() => onCitationClick?.(c.id)}
          disabled={!onCitationClick}
          aria-label={`Highlight source ${c.id}: ${c.title}`}
          title={c.title}
          className={cn(
            "inline-flex max-w-[14rem] items-center gap-1 rounded-md border border-border bg-surface-2 px-1.5 py-0.5 text-[11px]",
            "transition-colors hover:border-primary/50 hover:bg-primary/10 motion-reduce:transition-none",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default",
          )}
        >
          <span className="font-mono text-orchid">[{c.id}]</span>
          <span className="truncate text-muted-foreground">{c.title}</span>
        </button>
      ))}
    </div>
  );
}

function TraceStep({
  agent,
  iteration,
  last,
  citations,
  onCitationClick,
}: {
  agent: string;
  iteration: AgentTraceIteration;
  last: boolean;
  citations: Citation[];
  onCitationClick?: (id: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const config = agentConfig(agent);
  const details = paramLines(iteration);
  const { result } = iteration;
  const hasResult = Boolean(result.summary || result.results_count || result.duration_ms);
  const expandable = iteration.reasoning.length > CLAMP_AT || details.length > 0 || Boolean(result.error);

  return (
    <li className="relative flex gap-3 pb-4 last:pb-0" data-testid="trace-step">
      {/* The timeline: a dot per step, joined by a line. */}
      <span className="relative flex w-4 shrink-0 justify-center" aria-hidden="true">
        <span className={cn("mt-1.5 size-2.5 rounded-full ring-4 ring-card", config.iconClass, "bg-current")} />
        {!last && <span className="absolute top-4 bottom-[-0.375rem] w-px bg-foreground/20" />}
      </span>
      <Collapsible open={open} onOpenChange={setOpen} className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-[13px] font-medium">
            Step {iteration.iteration} · {agentActionLabel(iteration.action.type)}
          </span>
          <ConfidenceChange before={iteration.confidence_before} after={iteration.confidence_after} />
        </div>
        {iteration.reasoning && (
          <p
            className={cn(
              "mt-1 text-[13px] leading-relaxed text-muted-foreground [overflow-wrap:anywhere]",
              !open && "line-clamp-2",
            )}
          >
            {iteration.reasoning}
          </p>
        )}
        {hasResult && (
          <p className="mt-1 font-mono text-[11px] text-muted-foreground [overflow-wrap:anywhere]">
            {result.summary || `${result.results_count} results`}
            {result.duration_ms > 0 && ` · ${formatDuration(result.duration_ms)}`}
          </p>
        )}
        <CitationChips ids={iteration.citation_ids} citations={citations} onCitationClick={onCitationClick} />
        {expandable && (
          <>
            <CollapsibleContent>
              <ul className="mt-2 space-y-1 rounded-lg border border-border bg-surface-2 px-3 py-2 text-xs text-muted-foreground">
                {details.map((d) => (
                  <li key={d} className="[overflow-wrap:anywhere]">
                    {d}
                  </li>
                ))}
                {result.error && <li className="text-destructive">Problem: {result.error}</li>}
                {result.results_count > 0 && <li>Results: {result.results_count}</li>}
              </ul>
            </CollapsibleContent>
            <CollapsibleTrigger
              className="mt-1 inline-flex items-center gap-1 rounded-md px-1 py-0.5 text-xs text-orchid hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              aria-label={`${open ? "Hide" : "Show"} details for ${config.label} step ${iteration.iteration}`}
            >
              <ChevronDown
                className={cn("size-3 transition-transform motion-reduce:transition-none", open && "rotate-180")}
                aria-hidden="true"
              />
              {open ? "Less" : "Details"}
            </CollapsibleTrigger>
          </>
        )}
      </Collapsible>
    </li>
  );
}

function Findings({ run }: { run: AgentTraceRun }) {
  const f = run.findings;
  if (!f) return null;
  const groups: [string, string[]][] = [
    [run.agent_type === "factcheck" ? "Confirmed" : "Key claims", asStrings(f.key_claims)],
    ["Disagreements", asStrings(f.contradictions_found)],
    [run.agent_type === "factcheck" ? "Couldn't confirm" : "Still missing", asStrings(f.gaps_identified)],
  ];
  const shown = groups.filter(([, items]) => items.length > 0);
  if (shown.length === 0) return null;
  return (
    <div className="mt-3 space-y-2 rounded-lg border border-border bg-surface-2 px-3 py-2.5">
      <p className="meta-label !text-[10px]">Reported to the coordinator</p>
      {shown.map(([title, items]) => (
        <div key={title}>
          <p className="text-xs font-medium">{title}</p>
          <ul className="mt-0.5 list-disc space-y-0.5 pl-4 text-xs text-muted-foreground">
            {items.map((item) => (
              <li key={item} className="[overflow-wrap:anywhere]">
                {item}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

function AgentRunCard({
  run,
  citations,
  onCitationClick,
}: {
  run: AgentTraceRun;
  citations: Citation[];
  onCitationClick?: (id: number) => void;
}) {
  const config = agentConfig(run.agent_type);
  const Icon = config.icon;
  return (
    <section
      aria-label={`${config.label} agent`}
      data-agent={run.agent_type}
      className="rounded-[16px] border border-border bg-card px-4 py-3.5"
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className={cn("grid size-7 shrink-0 place-items-center rounded-full", config.iconClass)} aria-hidden="true">
          <Icon className="size-3.5" />
        </span>
        <Badge variant="outline" className={cn("h-5 px-1.5 text-[11px]", config.badgeClass)}>
          {config.label}
        </Badge>
        <span className="ml-auto font-mono text-[11px] text-muted-foreground">
          {run.total_iterations} {run.total_iterations === 1 ? "step" : "steps"}
          {run.total_duration_ms > 0 && ` · ${formatDuration(run.total_duration_ms)}`}
          {` · ${formatConfidence(run.final_confidence)} confident`}
        </span>
      </header>
      {run.error && (
        <p role="note" className="mt-2 flex items-start gap-1.5 text-xs text-amber-800 dark:text-amber-200">
          <AlertTriangle className="mt-px size-3.5 shrink-0" aria-hidden="true" />
          <span>This agent {run.error}; the answer was written without it.</span>
        </p>
      )}
      {run.iterations.length > 0 && (
        <ol aria-label={`${config.label} steps`} className="mt-3">
          {run.iterations.map((it, i) => (
            <TraceStep
              key={`${run.agent_type}-${it.iteration}`}
              agent={run.agent_type}
              iteration={it}
              last={i === run.iterations.length - 1}
              citations={citations}
              onCitationClick={onCitationClick}
            />
          ))}
        </ol>
      )}
      <Findings run={run} />
    </section>
  );
}

/** Who the coordinator sent, and why. */
function DecisionTree({ trace }: { trace: TurnTrace }) {
  const coordinator = agentConfig("coordinator");
  const Icon = coordinator.icon;
  const kind = questionKindLabel(trace.route);
  const team = trace.agents_dispatched.filter((d) => d.agent !== "coordinator");
  return (
    <section aria-label="Decision" className="rounded-[16px] border border-border bg-card px-4 py-3.5">
      <div className="flex items-start gap-2.5">
        <span className={cn("grid size-7 shrink-0 place-items-center rounded-full", coordinator.iconClass)} aria-hidden="true">
          <Icon className="size-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[13px] font-medium">
            {team.length > 0 ? `Coordinator sent ${listAgents(team.map((d) => d.agent))}` : "Coordinator researched it alone"}
          </p>
          {kind && <p className="meta-label mt-0.5 !text-[10px]">{kind}</p>}
          {trace.reasoning && (
            <p className="mt-1 text-[13px] leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">
              {trace.reasoning}
            </p>
          )}
        </div>
      </div>
      <ul aria-label="Agents dispatched" className="mt-3 space-y-2 pl-3">
        {trace.agents_dispatched.map((d) => {
          const config = agentConfig(d.agent);
          return (
            <li key={d.agent} className="flex items-start gap-2 text-xs">
              <CornerDownRight className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
              <Badge variant="outline" className={cn("h-5 shrink-0 px-1.5 text-[11px]", config.badgeClass)}>
                {config.label}
              </Badge>
              <span className="text-muted-foreground [overflow-wrap:anywhere]">{d.reason}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/**
 * Every decision the research agents made for one answer: who the
 * coordinator sent and why, then each agent's steps as a timeline
 * (reasoning → action → result → confidence change). Steps link to the
 * citations they produced.
 */
export function AgentTrace({ trace, citations = [], onCitationClick, className }: AgentTraceProps) {
  const steps = traceStepCount(trace);
  const agents = trace.traces.length;
  return (
    <div className={cn("flex flex-col gap-3", className)} aria-label="Agent trace" role="region">
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="trace-summary">
        <Workflow className="size-3.5" aria-hidden="true" />
        {agents} {agents === 1 ? "agent" : "agents"} · {steps} {steps === 1 ? "step" : "steps"}
      </p>
      <DecisionTree trace={trace} />
      {trace.traces.map((run) => (
        <AgentRunCard key={run.agent_type} run={run} citations={citations} onCitationClick={onCitationClick} />
      ))}
    </div>
  );
}
