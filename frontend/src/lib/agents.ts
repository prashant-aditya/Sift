import {
  BookOpen,
  Brain,
  CircleCheck,
  MessageSquare,
  type LucideIcon,
} from "lucide-react";
import type {
  AgentActionEventData,
  AgentEvent,
  AgentRunSummary,
  AgentType,
} from "@/types/agent";

export interface AgentConfig {
  label: string;
  icon: LucideIcon;
  /** Badge: tinted background and text, readable in light and dark. */
  badgeClass: string;
  /** The round icon holder on each step. */
  iconClass: string;
}

/** One colour per agent: coordinator slate, academic blue, practitioner
 * amber, fact-checker green. */
export const AGENT_CONFIG: Record<AgentType, AgentConfig> = {
  coordinator: {
    label: "Coordinator",
    icon: Brain,
    badgeClass:
      "border-slate-500/30 bg-slate-500/15 text-slate-700 dark:text-slate-200",
    iconClass: "bg-slate-500/15 text-slate-700 dark:text-slate-200",
  },
  academic: {
    label: "Academic",
    icon: BookOpen,
    badgeClass:
      "border-blue-500/30 bg-blue-500/15 text-blue-700 dark:text-blue-200",
    iconClass: "bg-blue-500/15 text-blue-700 dark:text-blue-200",
  },
  practitioner: {
    label: "Practitioner",
    icon: MessageSquare,
    badgeClass:
      "border-amber-500/30 bg-amber-500/15 text-amber-800 dark:text-amber-200",
    iconClass: "bg-amber-500/15 text-amber-800 dark:text-amber-200",
  },
  factcheck: {
    label: "Fact-checker",
    icon: CircleCheck,
    badgeClass:
      "border-green-500/30 bg-green-500/15 text-green-800 dark:text-green-200",
    iconClass: "bg-green-500/15 text-green-800 dark:text-green-200",
  },
};

export function agentConfig(agent: string | undefined): AgentConfig {
  return AGENT_CONFIG[(agent ?? "") as AgentType] ?? AGENT_CONFIG.coordinator;
}

const ACTION_LABELS: Record<string, string> = {
  dispatch: "Assigning specialists",
  decompose: "Planning",
  search: "Searching",
  refine: "Rewording a search",
  verify: "Checking a claim",
  expand: "Exploring a related topic",
  recall: "Checking past research",
  synthesize: "Writing the answer",
};

/** A step's label. A tool added on the server (AGENT_EXTRA_TOOLS) is shown
 *  by name: "run_python" becomes "Using run python". */
export function agentActionLabel(action: string | undefined): string {
  if (!action) return "Thinking";
  return ACTION_LABELS[action] ?? `Using ${action.replace(/_/g, " ")}`;
}

const ROUTE_LABELS: Record<string, string> = {
  simple: "Focused question",
  comparison: "Comparison",
  theory: "Theory question",
  implementation: "How-to question",
};

/** The coordinator's reading of the question, for the trace header. */
export function questionKindLabel(kind: string | null | undefined): string | null {
  return kind ? (ROUTE_LABELS[kind] ?? null) : null;
}

/** "Academic, Practitioner and Fact-checker". */
export function listAgents(agents: readonly string[]): string {
  const labels = agents.map((a) => agentConfig(a).label);
  if (labels.length <= 1) return labels.join("");
  return `${labels.slice(0, -1).join(", ")} and ${labels.at(-1)}`;
}

/** The panel headline once a run ends: steps, confidence and, for a team
 * run, how many specialists took part. */
export function describeRunSummary(summary: AgentRunSummary): string {
  const steps = `${summary.iterations} ${summary.iterations === 1 ? "step" : "steps"}`;
  const team =
    summary.mode === "multi" && summary.agents?.length
      ? `${summary.agents.length} ${summary.agents.length === 1 ? "agent" : "agents"} · `
      : "";
  return `${team}${steps} · ${formatConfidence(summary.confidence)} confident${summary.insufficient ? " · limited evidence" : ""}`;
}

/** "880 ms", "1.6 s" (a no-break space keeps the unit with the number). */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}\u00a0ms`;
  return `${(ms / 1000).toFixed(1)}\u00a0s`;
}

/** One step of the agent's run: everything it reported for one iteration. */
export interface AgentStepView {
  key: string;
  agent: AgentType;
  iteration: number;
  /** When the step started (its first event). */
  at: number;
  reasoning: string;
  action?: AgentActionEventData;
  result?: { resultsCount: number; durationMs: number; summary?: string };
  confidence?: number;
  decision?: "continue" | "synthesize";
  gaps: string[];
}

/**
 * Groups the event stream into steps, one per agent and iteration, in the
 * order they started. A thinking event with no action after it is the
 * agent deciding to answer.
 */
export function groupAgentSteps(events: AgentEvent[]): AgentStepView[] {
  const steps: AgentStepView[] = [];
  const byKey = new Map<string, AgentStepView>();
  const latest = new Map<string, AgentStepView>();

  for (const event of events) {
    const agent = event.data.agent ?? "coordinator";
    const prev = latest.get(agent);
    // Without a step number, thinking starts the next step and every other
    // event belongs to the agent's current one.
    const iteration =
      event.data.iteration ??
      (event.type === "thinking" ? (prev?.iteration ?? 0) + 1 : (prev?.iteration ?? 1));
    const key = `${agent}:${iteration}`;
    let step = byKey.get(key);
    if (!step) {
      step = { key, agent, iteration, at: event.at, reasoning: "", gaps: [] };
      byKey.set(key, step);
      steps.push(step);
    }
    latest.set(agent, step);

    switch (event.type) {
      case "thinking":
        step.reasoning = event.data.reasoning ?? "";
        break;
      case "action":
        step.action = event.data;
        break;
      case "action_complete":
        step.result = {
          resultsCount: event.data.results_count ?? 0,
          durationMs: event.data.duration_ms ?? 0,
          summary: event.data.summary,
        };
        break;
      case "evaluation":
        step.confidence = event.data.confidence;
        step.decision = event.data.decision;
        step.gaps = Array.isArray(event.data.gaps) ? event.data.gaps : [];
        break;
    }
  }
  return steps;
}

/**
 * A short "what is it doing now" line for the panel header. A step with
 * reasoning but no action is the agent deciding to answer once the answer
 * is being written (`answering`), and still thinking before that.
 */
export function describeLatestStep(
  step: AgentStepView | undefined,
  answering = false,
): string {
  if (!step) return "Starting";
  const n = `Step ${step.iteration}`;
  if (!step.action) return `${n} · ${answering ? agentActionLabel("synthesize") : "Thinking"}`;
  if (!step.result) return `${n} · ${agentActionLabel(step.action.action)}`;
  if (step.confidence == null) return `${n} · Reviewing what it found`;
  return `${n} · ${formatConfidence(step.confidence)} confident`;
}

export function formatConfidence(value: number): string {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

export function formatStepTime(at: number): string {
  const d = new Date(at);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
