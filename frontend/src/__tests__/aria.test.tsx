/**
 * Day 29: what screen readers are told. The streamed answer is a polite live
 * region, the run's progress is announced from one region that stays
 * mounted, citation markers name their source, and graph nodes name their
 * entity and type.
 */
import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";
import { ResearchStream } from "@/components/research/ResearchStream";
import { RunProgress } from "@/components/research/RunProgress";
import { PhaseIndicator } from "@/components/research/PhaseIndicator";
import { EntityTable, entityLabel } from "@/components/knowledge/KnowledgeGraph";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { Citation } from "@/types/research";
import type { Entity } from "@/types/knowledge";

const CITATIONS: Citation[] = [
  { id: 1, title: "Raft: In Search of an Understandable Consensus Algorithm", url: "https://raft.github.io/raft.pdf", source_name: "arxiv", relevance_score: 0.9 },
  { id: 2, title: "Paxos Made Simple", url: "https://lamport.azurewebsites.net/pubs/paxos-simple.pdf", source_name: "wikipedia", relevance_score: 0.8 },
];

function stream(props: Partial<React.ComponentProps<typeof ResearchStream>> = {}) {
  return render(
    <TooltipProvider>
      <ResearchStream tokens="Raft elects a leader [1]; Paxos does not need one [2] [7]." citations={CITATIONS} isStreaming {...props} />
    </TooltipProvider>,
  );
}

describe("streamed answer", () => {
  // Load the on-demand Markdown renderer up front: its first import pulls in
  // the whole parser and can take over a second on a cold run, longer than
  // findByRole waits. The lazy import then resolves from the module cache.
  beforeAll(async () => {
    await import("@/components/research/Markdown");
  });

  it("is a polite live region that announces only what was added", () => {
    stream();
    const region = screen.getByRole("region", { name: "Research results" });
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).toHaveAttribute("aria-atomic", "false");
    // Not a tab stop: it isn't a scroll box, and it would have no visible focus.
    expect(region).not.toHaveAttribute("tabindex");
  });

  it("is not live for a saved answer, and takes its name from the question", () => {
    stream({ live: false, isStreaming: false, label: "Answer to: How do Raft and Paxos differ?" });
    const region = screen.getByRole("region", { name: "Answer to: How do Raft and Paxos differ?" });
    expect(region).not.toHaveAttribute("aria-live");
  });

  it("names each citation marker after its source", async () => {
    stream();
    // The Markdown renderer loads on demand; the markers appear with it.
    expect(await screen.findByRole("button", { name: `Source 1: ${CITATIONS[0].title}` })).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: `Source 2: ${CITATIONS[1].title}` })).toHaveTextContent("2");
    // A marker without a matching source still has a name.
    expect(screen.getByRole("button", { name: "Citation 7" })).toBeInTheDocument();
  });
});

describe("run progress", () => {
  const base = { sourceStatuses: [], subQueries: [], isStreaming: true, hasAnswer: false };

  it("announces each phase, then the finished answer, from the same live region", () => {
    const { rerender } = render(<RunProgress {...base} phase="searching" />);
    const live = screen.getByText("Searching sources…").closest('[aria-live="polite"]');
    expect(live).not.toBeNull();
    expect(live).toHaveAttribute("role", "status");

    rerender(<RunProgress {...base} phase="synthesizing" hasAnswer />);
    expect(live).toHaveTextContent("Writing the answer…");
    expect(live).toBeInTheDocument();

    rerender(<RunProgress {...base} phase="complete" isStreaming={false} hasAnswer />);
    expect(live).toHaveTextContent("Answer ready");
    expect(live).toBeInTheDocument();
  });

  it("has a single live region for the phase (no nested announcements)", () => {
    render(<RunProgress {...base} phase="retrieving" />);
    const text = screen.getByText("Comparing passages and ranking relevant evidence…");
    const regions = [];
    for (let el: Element | null = text; el; el = el.parentElement) {
      if (el.hasAttribute("aria-live")) regions.push(el);
    }
    expect(regions).toHaveLength(1);
  });

  it("keeps the phase indicator's own region mounted between phases", () => {
    const { rerender } = render(<PhaseIndicator phase="decomposing" />);
    const status = screen.getByRole("status");
    rerender(<PhaseIndicator phase="searching" />);
    expect(screen.getByRole("status")).toBe(status);
    expect(status).toHaveTextContent("Searching sources…");
  });
});

describe("knowledge graph", () => {
  const entity = (name: string, type: string): Entity => ({
    id: name,
    name,
    type,
    mention_count: 2,
    first_seen: "2026-12-01T00:00:00Z",
    last_seen: "2026-12-20T00:00:00Z",
  });

  it("names a node by its entity and type", () => {
    expect(entityLabel({ name: "kafka", type: "technology" })).toBe("Entity kafka, technology");
  });

  it("names each row in the list view the same way", () => {
    render(<EntityTable nodes={[entity("kafka", "technology"), entity("raft", "algorithm")]} onOpen={() => {}} />);
    expect(screen.getByRole("button", { name: "Entity kafka, technology" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Entity raft, algorithm" })).toBeInTheDocument();
  });
});
