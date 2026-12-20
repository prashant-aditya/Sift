import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { AgentThinking } from "@/components/agent/AgentThinking";
import { parseAgentEvent } from "@/hooks/useResearch";
import type { AgentEvent } from "@/types/agent";

const T0 = new Date(2026, 11, 20, 14, 30, 0).getTime();
const LONG_REASONING =
  "The forum answers disagree about whether readers ever block writers under heavy load, " +
  "so the claim needs checking against the PostgreSQL documentation and papers before it goes into the answer.";

function ev(type: string, data: Record<string, unknown>, at = T0): AgentEvent {
  const parsed = parseAgentEvent(`agent_${type}`, JSON.stringify(data), at);
  if (!parsed) throw new Error(type);
  return parsed;
}

const EVENTS: AgentEvent[] = [
  ev("thinking", { agent: "coordinator", iteration: 1, reasoning: "Searching the question first." }),
  ev("action", { agent: "coordinator", iteration: 1, action: "search", queries: ["postgresql mvcc"], sources: ["wikipedia", "arxiv"] }),
  ev("action_complete", {
    agent: "coordinator",
    iteration: 1,
    action: "search",
    results_count: 12,
    duration_ms: 2400,
    summary: "Searched: 12 new results (14 passages) from arxiv, wikipedia",
  }),
  ev("evaluation", { agent: "coordinator", iteration: 1, confidence: 0.55, gaps: ["No benchmark numbers"], decision: "continue" }),
  ev("thinking", { agent: "factcheck", iteration: 2, reasoning: LONG_REASONING }, T0 + 5000),
  ev("action", { agent: "factcheck", iteration: 2, action: "verify", claim: "Readers never block writers", sources: ["wikipedia"] }, T0 + 5000),
];

afterEach(() => {
  window.localStorage.clear();
});

async function openPanel() {
  const user = userEvent.setup();
  await user.click(screen.getByRole("switch", { name: "Show agent reasoning" }));
  return { user, log: screen.getByRole("log", { name: "Agent steps" }) };
}

describe("AgentThinking", () => {
  it("renders nothing for runs without an agent", () => {
    const { container } = render(<AgentThinking events={[]} isStreaming />);
    expect(container).toBeEmptyDOMElement();
  });

  it("is hidden by default, with a one-line status", () => {
    render(<AgentThinking events={EVENTS} isStreaming />);
    expect(screen.getByRole("switch", { name: "Show agent reasoning" })).not.toBeChecked();
    expect(screen.queryByRole("log")).toBeNull();
    expect(screen.getByTestId("agent-headline")).toHaveTextContent("Step 2 · Checking a claim");
  });

  it("shows and hides the steps, and remembers the choice", async () => {
    const { rerender } = render(<AgentThinking events={EVENTS} isStreaming />);
    const { user, log } = await openPanel();
    expect(within(log).getAllByRole("listitem")).toHaveLength(2);
    expect(window.localStorage.getItem("sift:show-agent-reasoning")).toBe("1");

    // A new run (fresh component) opens the same way.
    rerender(<AgentThinking key="next" events={EVENTS} isStreaming />);
    expect(screen.getByRole("log", { name: "Agent steps" })).toBeInTheDocument();

    await user.click(screen.getByRole("switch", { name: "Show agent reasoning" }));
    expect(screen.queryByRole("log")).toBeNull();
    expect(window.localStorage.getItem("sift:show-agent-reasoning")).toBe("0");
  });

  it("shows each step's agent, action, reasoning, outcome and time", async () => {
    render(<AgentThinking events={EVENTS} isStreaming />);
    const { log } = await openPanel();
    const [first, second] = within(log).getAllByRole("listitem");

    expect(within(first).getByText("Coordinator")).toHaveClass("text-slate-700");
    expect(first).toHaveTextContent("Step 1 · Searching");
    expect(first).toHaveTextContent("Searching the question first.");
    expect(first).toHaveTextContent("Searched: 12 new results (14 passages) from arxiv, wikipedia · 2.4 s");
    expect(first).toHaveTextContent("Confidence 55% · keep researching");
    expect(within(first).getByText("14:30:00")).toHaveAttribute("datetime", new Date(T0).toISOString());

    expect(within(second).getByText("Fact-checker")).toHaveClass("text-green-800");
    expect(second).toHaveTextContent("Step 2 · Checking a claim");
    expect(second).toHaveAttribute("data-agent", "factcheck");
    expect(within(second).getByLabelText("Working")).toBeInTheDocument();
  });

  it("expands a step to its full reasoning and details", async () => {
    render(<AgentThinking events={EVENTS} isStreaming />);
    const { user, log } = await openPanel();
    const second = within(log).getAllByRole("listitem")[1];
    const reasoning = within(second).getByText(LONG_REASONING);
    expect(reasoning).toHaveClass("line-clamp-2");
    expect(within(second).queryByText("Claim: Readers never block writers")).toBeNull();

    const expand = within(second).getByRole("button", { name: "Show details for step 2" });
    expect(expand).toHaveAttribute("aria-expanded", "false");
    await user.click(expand);
    expect(reasoning).not.toHaveClass("line-clamp-2");
    expect(within(second).getByText("Claim: Readers never block writers")).toBeInTheDocument();
    expect(within(second).getByText("Sources: wikipedia")).toBeInTheDocument();
    expect(within(second).getByRole("button", { name: "Hide details for step 2" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("names a thinking-only last step as the decision to answer", async () => {
    const events = [...EVENTS.slice(0, 4), ev("thinking", { agent: "coordinator", iteration: 2, reasoning: "Enough evidence." })];
    render(<AgentThinking events={events} isStreaming answering />);
    expect(screen.getByTestId("agent-headline")).toHaveTextContent("Step 2 · Writing the answer");
    const { log } = await openPanel();
    const last = within(log).getAllByRole("listitem")[1];
    expect(last).toHaveTextContent("Decided the evidence answers the question");
  });

  it("summarizes the finished run", () => {
    render(
      <AgentThinking
        events={EVENTS}
        isStreaming={false}
        summary={{ iterations: 3, confidence: 0.32, insufficient: true, tools_used: [], stop_reason: "" }}
      />,
    );
    expect(screen.getByTestId("agent-headline")).toHaveTextContent(
      "3 steps · 32% confident · limited evidence",
    );
  });

  it("shows the coordinator handing the question to specialists", async () => {
    render(
      <AgentThinking
        events={[
          ev("thinking", { agent: "coordinator", iteration: 1, reasoning: "Two approaches compared." }),
          ev("action", {
            agent: "coordinator",
            iteration: 1,
            action: "dispatch",
            kind: "comparison",
            agents: [
              { agent: "academic", reason: "Papers and reference works." },
              { agent: "practitioner", reason: "Production experience." },
            ],
          }),
          ev("thinking", { agent: "factcheck", iteration: 1, reasoning: "Checking a claim." }),
          ev("action", { agent: "factcheck", iteration: 1, action: "verify", claim: "X is faster", from_agent: "academic" }),
        ]}
        isStreaming
      />,
    );
    const { user, log } = await openPanel();
    const [dispatch, verify] = within(log).getAllByRole("listitem");
    expect(dispatch).toHaveTextContent("Step 1 · Assigning specialists");
    await user.click(within(dispatch).getByRole("button", { name: "Show details for step 1" }));
    expect(dispatch).toHaveTextContent("Academic: Papers and reference works.");
    expect(dispatch).toHaveTextContent("Practitioner: Production experience.");
    await user.click(within(verify).getByRole("button", { name: "Show details for step 1" }));
    expect(verify).toHaveTextContent("From: Academic agent");
  });

  it("summarizes a team run", () => {
    render(
      <AgentThinking
        events={[ev("thinking", { agent: "coordinator", iteration: 1, reasoning: "x" })]}
        isStreaming={false}
        summary={{
          iterations: 5,
          confidence: 0.79,
          insufficient: false,
          tools_used: [],
          stop_reason: "",
          mode: "multi",
          agents: ["academic", "practitioner", "factcheck"],
        }}
      />,
    );
    expect(screen.getByTestId("agent-headline")).toHaveTextContent("3 agents · 5 steps · 79% confident");
  });
});
