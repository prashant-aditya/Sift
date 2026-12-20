import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch,
}));

import { AgentTrace } from "@/components/agent/AgentTrace";
import { AgentTraceSheet } from "@/components/agent/AgentTraceSheet";
import { ApiError } from "@/lib/api";
import { mockAgentTrace } from "@/lib/agent-trace";
import { MOCK_CITATIONS } from "@/lib/mock-sse";
import type { TurnTrace } from "@/types/agent";

beforeAll(() => {
  // jsdom has no layout, so no scrolling.
  Element.prototype.scrollIntoView = vi.fn();
});

afterEach(() => {
  apiFetch.mockReset();
});

function teamTrace(): TurnTrace {
  return mockAgentTrace("s1", "t1");
}

describe("AgentTrace", () => {
  it("shows who was dispatched and why", () => {
    render(<AgentTrace trace={teamTrace()} citations={MOCK_CITATIONS} />);
    expect(screen.getByTestId("trace-summary")).toHaveTextContent("4 agents · 5 steps");
    const decision = screen.getByRole("region", { name: "Decision" });
    expect(decision).toHaveTextContent("Coordinator sent Academic, Practitioner and Fact-checker");
    expect(decision).toHaveTextContent("Comparison");
    const dispatched = within(decision).getByRole("list", { name: "Agents dispatched" });
    expect(within(dispatched).getAllByRole("listitem")).toHaveLength(3);
    expect(dispatched).toHaveTextContent("Checks the key claims the other agents report.");
  });

  it("renders every iteration of every agent: reasoning, action, result, confidence", () => {
    render(<AgentTrace trace={teamTrace()} citations={MOCK_CITATIONS} />);
    expect(screen.getAllByTestId("trace-step")).toHaveLength(5);
    const academic = screen.getByRole("region", { name: "Academic agent" });
    expect(academic).toHaveTextContent("1 step · 1.2 s · 78% confident");
    const step = within(academic).getByTestId("trace-step");
    expect(step).toHaveTextContent("Step 1 · Searching");
    expect(step).toHaveTextContent("Looking for papers");
    expect(step).toHaveTextContent("Searched: 6 new results (14 passages) from arxiv, wikipedia · 1.2 s");
    expect(within(step).getByLabelText("Confidence 0% to 78%")).toHaveTextContent("+78");
    // What it reported back.
    expect(academic).toHaveTextContent("Reported to the coordinator");
    expect(academic).toHaveTextContent("Key claims");

    const factcheck = screen.getByRole("region", { name: "Fact-checker agent" });
    const [, second] = within(factcheck).getAllByTestId("trace-step");
    expect(within(second).getByLabelText("Confidence 100% to 75%")).toHaveTextContent("-25");
    expect(factcheck).toHaveTextContent("Couldn't confirm");
  });

  it("each step expands to its full details", async () => {
    const user = userEvent.setup();
    render(<AgentTrace trace={teamTrace()} citations={MOCK_CITATIONS} />);
    const factcheck = screen.getByRole("region", { name: "Fact-checker agent" });
    const button = within(factcheck).getByRole("button", { name: "Show details for Fact-checker step 2" });
    await user.click(button);
    expect(factcheck).toHaveTextContent("Claim: Teams report transformer inference");
    expect(factcheck).toHaveTextContent("From: Practitioner agent");
    expect(factcheck).toHaveTextContent("Sources: hackernews, duckduckgo");
    await user.click(within(factcheck).getByRole("button", { name: "Hide details for Fact-checker step 2" }));
  });

  it("a step's citation chip highlights that citation", async () => {
    const user = userEvent.setup();
    const onCitationClick = vi.fn();
    render(<AgentTrace trace={teamTrace()} citations={MOCK_CITATIONS} onCitationClick={onCitationClick} />);
    const academic = screen.getByRole("region", { name: "Academic agent" });
    await user.click(
      within(academic).getByRole("button", { name: "Highlight source 3: Transformer Architecture Explained" }),
    );
    expect(onCitationClick).toHaveBeenCalledWith(3);
  });

  it("says when an agent failed", () => {
    const trace = teamTrace();
    trace.traces[2] = { ...trace.traces[2], iterations: [], error: "timed out", findings: null };
    render(<AgentTrace trace={trace} />);
    expect(screen.getByRole("region", { name: "Practitioner agent" })).toHaveTextContent(
      "This agent timed out; the answer was written without it.",
    );
  });
});

describe("AgentTraceSheet", () => {
  it("loads the saved trace when opened", async () => {
    const user = userEvent.setup();
    apiFetch.mockResolvedValue(teamTrace());
    render(<AgentTraceSheet sessionId="s1" turnId="t1" citations={MOCK_CITATIONS} question="Transformers vs RNNs?" />);
    expect(apiFetch).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "View agent trace" }));
    const sheet = await screen.findByRole("dialog");
    expect(sheet).toHaveTextContent("How the agents researched: Transformers vs RNNs?");
    expect(await within(sheet).findByRole("region", { name: "Agent trace" })).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/sessions/s1/turns/t1/trace");
  });

  it("falls back cleanly when the answer has no trace", async () => {
    const user = userEvent.setup();
    apiFetch.mockRejectedValue(new ApiError(404, { detail: "No agent trace for this answer" }));
    render(<AgentTraceSheet sessionId="s1" turnId="t1" />);
    await user.click(screen.getByRole("button", { name: "View agent trace" }));
    expect(await screen.findByText("No agent trace for this answer")).toBeInTheDocument();
  });

  it("uses the live run when nothing was saved, and reports load errors", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<AgentTraceSheet fallback={teamTrace()} />);
    await user.click(screen.getByRole("button", { name: "View agent trace" }));
    expect(await screen.findByRole("region", { name: "Agent trace" })).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();
    unmount();

    apiFetch.mockRejectedValueOnce(new ApiError(500, {}));
    render(<AgentTraceSheet sessionId="s1" turnId="t1" />);
    await user.click(screen.getByRole("button", { name: "View agent trace" }));
    expect(await screen.findByText("Couldn't load the agent trace")).toBeInTheDocument();
    apiFetch.mockResolvedValueOnce(teamTrace());
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.getByRole("region", { name: "Agent trace" })).toBeInTheDocument());
  });

  it("picking a citation closes the sheet and moves focus to it in the answer", async () => {
    const user = userEvent.setup();
    const onCitationClick = vi.fn();
    apiFetch.mockResolvedValue(teamTrace());
    render(
      <>
        <article aria-label="Answer">
          Text <button type="button" data-citation-id="3">3</button>
        </article>
        <AgentTraceSheet sessionId="s1" turnId="t1" citations={MOCK_CITATIONS} onCitationClick={onCitationClick} />
      </>,
    );
    await user.click(screen.getByRole("button", { name: "View agent trace" }));
    const academic = await screen.findByRole("region", { name: "Academic agent" });
    await user.click(
      within(academic).getByRole("button", { name: "Highlight source 3: Transformer Architecture Explained" }),
    );
    expect(onCitationClick).toHaveBeenCalledWith(3);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(screen.getByRole("button", { name: "3" })).toHaveFocus());
  });
});
