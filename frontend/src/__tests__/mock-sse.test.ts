import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { createMockResponse } from "@/lib/mock-sse";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

async function eventNames(body?: unknown): Promise<string[]> {
  const pending = createMockResponse(body).text();
  await vi.runAllTimersAsync();
  const text = await pending;
  return [...text.matchAll(/^event: (\S+)$/gm)].map((m) => m[1]);
}

describe("mock research stream", () => {
  it("streams the agent's steps for Deep research", async () => {
    const names = await eventNames({ query: "q", depth: "deep" });
    expect(names[0]).toBe("status");
    for (const name of ["agent_thinking", "agent_action", "agent_action_complete", "agent_evaluation"]) {
      expect(names).toContain(name);
    }
    expect(names.at(-1)).toBe("complete");
    expect(names.indexOf("agent_thinking")).toBeLessThan(names.indexOf("token"));
  });

  it("sends the specialists for a Deep comparison", async () => {
    const pending = createMockResponse({ query: "Transformers vs RNNs for translation", depth: "deep" }).text();
    await vi.runAllTimersAsync();
    const text = await pending;
    expect(text).toContain("\"action\":\"dispatch\"");
    for (const agent of ["academic", "practitioner", "factcheck"]) {
      expect(text).toContain(`"agent":"${agent}"`);
    }
    const complete = JSON.parse(text.split("event: complete\ndata: ")[1].split("\n")[0]);
    expect(complete.turn_id).toMatch(/^mock-turn-/);
    expect(complete.agent).toMatchObject({ mode: "multi", agents: ["academic", "practitioner", "factcheck"] });
  });

  it("keeps the plain pipeline for other depths", async () => {
    const names = await eventNames({ query: "q", depth: "standard" });
    expect(names.some((n) => n.startsWith("agent_"))).toBe(false);
    expect(names.at(-1)).toBe("complete");
  });
});
