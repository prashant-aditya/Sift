import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
vi.mock("@/lib/api", () => ({ apiFetch: (...args: unknown[]) => apiFetch(...args) }));

import { fetchEntityDetail, fetchKnowledgeGraph } from "@/lib/knowledge";
import {
  DEFAULT_MOCK_GRAPH_SIZE,
  buildMockEntityDetail,
  buildMockGraphData,
  mockGraphSize,
  sessionSubgraph,
} from "@/lib/mock-knowledge";
import { MOCK_SESSIONS } from "@/lib/mock-sessions";
import { entityLabel } from "@/components/knowledge/KnowledgeGraph";

beforeEach(() => {
  apiFetch.mockReset();
});

afterEach(() => {
  vi.unstubAllEnvs();
});

describe("mock graph data", () => {
  it("is deterministic and links every entity to known sessions", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-18T00:00:00Z"));
    const a = buildMockGraphData(7, 30);
    const b = buildMockGraphData(7, 30);
    vi.useRealTimers();
    expect(a).toEqual(b);
    expect(a.nodes).toHaveLength(30);

    const sessionIds = new Set(MOCK_SESSIONS.map((s) => s.id));
    for (const node of a.nodes) {
      expect(node.session_ids?.length).toBeGreaterThan(0);
      for (const sid of node.session_ids ?? []) expect(sessionIds.has(sid)).toBe(true);
    }
    const nodeIds = new Set(a.nodes.map((n) => n.id));
    for (const edge of a.edges) {
      expect(nodeIds.has(edge.source_id) && nodeIds.has(edge.target_id)).toBe(true);
      expect(edge.source_id).not.toBe(edge.target_id);
    }
    expect(new Set(a.edges.map((e) => e.id)).size).toBe(a.edges.length);
  });

  it("reads its size from ?mock_nodes, within limits", () => {
    expect(mockGraphSize("?mock_nodes=200")).toBe(200);
    expect(mockGraphSize("?mock_nodes=99999")).toBe(1000);
    expect(mockGraphSize("?mock_nodes=abc")).toBe(DEFAULT_MOCK_GRAPH_SIZE);
    expect(mockGraphSize("?mock_nodes=0")).toBe(DEFAULT_MOCK_GRAPH_SIZE);
    expect(mockGraphSize("")).toBe(DEFAULT_MOCK_GRAPH_SIZE);
  });

  it("scopes a session subgraph to that session's entities", () => {
    const graph = buildMockGraphData(42, 60);
    const sub = sessionSubgraph(graph, "s-001");
    expect(sub.nodes.length).toBeGreaterThan(0);
    expect(sub.nodes.length).toBeLessThan(graph.nodes.length);
    expect(sub.nodes.every((n) => n.session_ids?.includes("s-001"))).toBe(true);
    const ids = new Set(sub.nodes.map((n) => n.id));
    expect(sub.edges.every((e) => ids.has(e.source_id) && ids.has(e.target_id))).toBe(true);
  });

  it("builds entity detail with neighbours and an oldest-first timeline", () => {
    const graph = buildMockGraphData(42, 60);
    const entity = graph.nodes.find((n) => (n.session_ids?.length ?? 0) > 1)!;
    const detail = buildMockEntityDetail(entity, graph);

    expect(detail.entity).toBe(entity);
    expect(detail.graph.nodes.some((n) => n.id === entity.id)).toBe(true);
    expect(
      detail.graph.edges.every((e) => e.source_id === entity.id || e.target_id === entity.id),
    ).toBe(true);
    expect(detail.timeline.map((t) => t.session_id).sort()).toEqual(
      [...(entity.session_ids ?? [])].sort(),
    );
    const stamps = detail.timeline.map((t) => t.researched_at);
    expect(stamps).toEqual([...stamps].sort());
  });
});

describe("knowledge API calls", () => {
  it("fetches the full or session graph from the backend", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "false");
    apiFetch.mockResolvedValue({ nodes: [], edges: [] });

    await fetchKnowledgeGraph();
    await fetchKnowledgeGraph("a b/c");

    expect(apiFetch.mock.calls.map((c) => c[0])).toEqual([
      "/api/v1/knowledge/graph",
      "/api/v1/sessions/a%20b%2Fc/graph",
    ]);
  });

  it("uses generated data and no network in mock mode", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "true");

    const graph = await fetchKnowledgeGraph();
    const session = await fetchKnowledgeGraph("s-002");

    expect(apiFetch).not.toHaveBeenCalled();
    expect(graph.nodes).toHaveLength(DEFAULT_MOCK_GRAPH_SIZE);
    expect(session.nodes.every((n) => n.session_ids?.includes("s-002"))).toBe(true);
  });

  it("requests entity detail by encoded name", async () => {
    vi.stubEnv("NEXT_PUBLIC_USE_MOCK", "false");
    const entity = {
      id: "e1",
      name: "publish/subscribe",
      type: "pattern",
      mention_count: 1,
      first_seen: "2026-12-01T00:00:00Z",
      last_seen: "2026-12-01T00:00:00Z",
    };
    apiFetch.mockResolvedValue({ entity, graph: { nodes: [entity], edges: [] }, timeline: [] });

    const detail = await fetchEntityDetail(entity, null);

    expect(apiFetch).toHaveBeenCalledWith("/api/v1/knowledge/entities/publish%2Fsubscribe");
    expect(detail.entity.name).toBe("publish/subscribe");
  });
});

describe("graph node labels", () => {
  it("name the entity and its type for screen readers", () => {
    expect(entityLabel({ name: "kafka", type: "technology" })).toBe(
      "Entity kafka, technology",
    );
  });
});
