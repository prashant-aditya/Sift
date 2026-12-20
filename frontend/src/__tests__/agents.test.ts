import { describe, expect, it } from "vitest";

import {
  AGENT_CONFIG,
  agentConfig,
  describeLatestStep,
  formatConfidence,
  formatStepTime,
  groupAgentSteps,
} from "@/lib/agents";
import { parseAgentEvent } from "@/hooks/useResearch";
import type { AgentEvent } from "@/types/agent";

const T0 = new Date(2026, 11, 20, 9, 5, 7).getTime();

function ev(type: string, data: Record<string, unknown>, at = T0): AgentEvent {
  const parsed = parseAgentEvent(`agent_${type}`, JSON.stringify(data), at);
  if (!parsed) throw new Error(`not an agent event: ${type}`);
  return parsed;
}

const RUN: AgentEvent[] = [
  ev("thinking", { agent: "coordinator", iteration: 1, reasoning: "Split it." }),
  ev("action", { agent: "coordinator", iteration: 1, action: "decompose" }),
  ev("action_complete", {
    agent: "coordinator",
    iteration: 1,
    action: "decompose",
    results_count: 3,
    duration_ms: 640,
    summary: "Split into 3 sub-questions",
  }),
  ev("evaluation", { agent: "coordinator", iteration: 1, confidence: 0, gaps: ["a"], decision: "continue" }),
  ev("thinking", { agent: "coordinator", iteration: 2, reasoning: "Search them." }, T0 + 2000),
  ev("action", {
    agent: "coordinator",
    iteration: 2,
    action: "search",
    queries: ["q1", "q2"],
    sources: ["arxiv"],
  }),
];

describe("agent colours", () => {
  it("gives each agent its own colour and icon", () => {
    expect(AGENT_CONFIG.coordinator.badgeClass).toContain("slate");
    expect(AGENT_CONFIG.academic.badgeClass).toContain("blue");
    expect(AGENT_CONFIG.practitioner.badgeClass).toContain("amber");
    expect(AGENT_CONFIG.factcheck.badgeClass).toContain("green");
    expect(new Set(Object.values(AGENT_CONFIG).map((c) => c.icon)).size).toBe(4);
  });

  it("falls back to the coordinator for unknown agents", () => {
    expect(agentConfig("nobody")).toBe(AGENT_CONFIG.coordinator);
    expect(agentConfig(undefined)).toBe(AGENT_CONFIG.coordinator);
  });
});

describe("parseAgentEvent", () => {
  it("stamps events with their arrival time", () => {
    const e = parseAgentEvent("agent_evaluation", '{"agent":"academic","confidence":0.5,"gaps":[]}', 42);
    expect(e).toEqual({
      type: "evaluation",
      data: { agent: "academic", confidence: 0.5, gaps: [] },
      at: 42,
    });
  });

  it("ignores other events and unusable data", () => {
    expect(parseAgentEvent("token", "{}")).toBeNull();
    expect(parseAgentEvent("agent_thinking", "not json")).toBeNull();
    expect(parseAgentEvent("agent_thinking", "null")).toBeNull();
  });
});

describe("groupAgentSteps", () => {
  it("makes one step per iteration with everything it reported", () => {
    const [first, second] = groupAgentSteps(RUN);
    expect(first).toMatchObject({
      agent: "coordinator",
      iteration: 1,
      at: T0,
      reasoning: "Split it.",
      result: { resultsCount: 3, durationMs: 640, summary: "Split into 3 sub-questions" },
      confidence: 0,
      decision: "continue",
      gaps: ["a"],
    });
    expect(first.action?.action).toBe("decompose");
    expect(second).toMatchObject({ iteration: 2, at: T0 + 2000, reasoning: "Search them." });
    expect(second.action?.queries).toEqual(["q1", "q2"]);
    expect(second.result).toBeUndefined();
  });

  it("keeps agents apart", () => {
    const steps = groupAgentSteps([
      ev("thinking", { agent: "academic", iteration: 1, reasoning: "Papers first." }),
      ev("thinking", { agent: "practitioner", iteration: 1, reasoning: "Forums first." }),
      ev("action", { agent: "academic", iteration: 1, action: "search" }),
    ]);
    expect(steps.map((s) => [s.agent, s.iteration, Boolean(s.action)])).toEqual([
      ["academic", 1, true],
      ["practitioner", 1, false],
    ]);
  });

  it("numbers steps itself when events carry no iteration", () => {
    const steps = groupAgentSteps([
      ev("thinking", { agent: "coordinator", reasoning: "One" }),
      ev("action", { agent: "coordinator", action: "search" }),
      ev("thinking", { agent: "coordinator", reasoning: "Two" }),
      ev("evaluation", { agent: "coordinator", confidence: 0.7, gaps: [] }),
    ]);
    expect(steps.map((s) => [s.iteration, s.reasoning, s.confidence])).toEqual([
      [1, "One", undefined],
      [2, "Two", 0.7],
    ]);
  });
});

describe("describeLatestStep", () => {
  const steps = groupAgentSteps(RUN);

  it("says what the agent is doing now", () => {
    expect(describeLatestStep(undefined)).toBe("Starting");
    expect(describeLatestStep(steps[1])).toBe("Step 2 · Searching");
    expect(describeLatestStep(steps[0])).toBe("Step 1 · 0% confident");
    const thinking = groupAgentSteps([ev("thinking", { agent: "coordinator", iteration: 4, reasoning: "Hm" })])[0];
    expect(describeLatestStep(thinking)).toBe("Step 4 · Thinking");
    expect(describeLatestStep(thinking, true)).toBe("Step 4 · Writing the answer");
  });

  it("formats confidence and time", () => {
    expect(formatConfidence(0.834)).toBe("83%");
    expect(formatConfidence(1.7)).toBe("100%");
    expect(formatStepTime(T0)).toBe("09:05:07");
  });
});
