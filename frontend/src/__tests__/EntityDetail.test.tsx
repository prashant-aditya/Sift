import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { Network } from "lucide-react";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));

const fetchEntityDetail = vi.fn();
vi.mock("@/lib/knowledge", () => ({
  fetchEntityDetail: (...args: unknown[]) => fetchEntityDetail(...args),
}));

import { EntityDetail } from "@/components/knowledge/EntityDetail";
import { EmptyState } from "@/components/shared/EmptyState";
import { ApiError } from "@/lib/api";
import type { Entity, GraphData } from "@/types/knowledge";

const kafka: Entity = {
  id: "k",
  name: "kafka",
  type: "technology",
  description: "Distributed log.",
  mention_count: 3,
  first_seen: "2026-12-01T10:00:00Z",
  last_seen: "2026-12-10T10:00:00Z",
  aliases: ["apache kafka"],
  session_ids: ["s1", "s2"],
};
const rabbit: Entity = { ...kafka, id: "r", name: "rabbitmq", aliases: [], mention_count: 1 };
const graph: GraphData = {
  nodes: [kafka, rabbit],
  edges: [{ id: "k:compared_with:r", source_id: "k", target_id: "r", type: "compared_with", confidence: 0.9 }],
};

function renderDetail(onSelect = vi.fn()) {
  render(
    <EntityDetail
      entity={kafka}
      open
      onOpenChange={() => {}}
      graph={graph}
      onSelectRelatedEntity={onSelect}
    />,
  );
  return onSelect;
}

beforeEach(() => {
  fetchEntityDetail.mockReset();
  push.mockReset();
});

describe("EntityDetail", () => {
  it("shows fields, aliases and a timeline that links to sessions", async () => {
    fetchEntityDetail.mockResolvedValue({
      entity: kafka,
      graph,
      timeline: [
        { session_id: "s1", session_name: "Brokers", turn_id: "t1", query: "kafka vs rabbitmq", researched_at: "2026-12-01T10:00:00Z" },
        { session_id: "s2", session_name: "Streams", turn_id: "t2", query: "kafka partitions", researched_at: "2026-12-10T10:00:00Z" },
      ],
    });

    renderDetail();

    expect(screen.getByText("Distributed log.")).toBeInTheDocument();
    expect(screen.getByText("apache kafka")).toBeInTheDocument();
    const timeline = await screen.findByRole("list", { name: "Sessions that mention this entity" });
    const links = timeline.querySelectorAll("a");
    expect(Array.from(links).map((a) => a.getAttribute("href"))).toEqual([
      "/session/s1",
      "/session/s2",
    ]);
    expect(timeline).toHaveTextContent("kafka vs rabbitmq");
    expect(fetchEntityDetail).toHaveBeenCalledWith(kafka, graph);
  });

  it("lists related entities and selects one on click", async () => {
    fetchEntityDetail.mockResolvedValue({ entity: kafka, graph, timeline: [] });
    const onSelect = renderDetail();

    await screen.findByText("No research sessions yet");
    await userEvent.click(screen.getByRole("button", { name: /rabbitmq/ }));

    expect(onSelect).toHaveBeenCalledWith(rabbit);
  });

  it("explains a missing entity", async () => {
    fetchEntityDetail.mockRejectedValue(new ApiError(404, {}));
    renderDetail();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "no longer in your knowledge graph",
    );
  });

  it("starts new research on the entity", async () => {
    fetchEntityDetail.mockResolvedValue({ entity: kafka, graph, timeline: [] });
    renderDetail();

    await userEvent.click(screen.getByRole("button", { name: "Research more" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/?q=kafka"));
  });
});

describe("EmptyState", () => {
  it("renders icon, title, description and action", () => {
    render(
      <EmptyState
        icon={Network}
        title="Nothing here"
        description="Run some research first."
        action={<button type="button">Go</button>}
      />,
    );
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Nothing here");
    expect(status).toHaveTextContent("Run some research first.");
    expect(screen.getByRole("button", { name: "Go" })).toBeInTheDocument();
  });
});
