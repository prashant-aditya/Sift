import { MOCK_SESSIONS } from "@/lib/mock-sessions";
import type {
  Entity,
  EntityDetailResponse,
  GraphData,
  Relationship,
  TimelineEntry,
} from "@/types/knowledge";

/** Deterministic PRNG so mock graphs look the same on every load. */
function mulberry32(seed: number) {
  return function rand() {
    let t = (seed += 0x6d2b79f5);
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const ENTITY_TYPES = [
  "technology",
  "concept",
  "organization",
  "person",
  "pattern",
  "algorithm",
  "protocol",
  "library",
  "service",
] as const;

const RELATIONSHIP_TYPES = [
  "compared_with",
  "depends_on",
  "implements",
  "alternative_to",
  "part_of",
  "used_by",
  "extends",
];

export const DEFAULT_MOCK_GRAPH_SIZE = 42;
const MAX_MOCK_GRAPH_SIZE = 1000;

/**
 * Mock-mode graph size: `?mock_nodes=200` on the page URL, else the default.
 * Lets demos and e2e tests render large graphs without a backend.
 */
export function mockGraphSize(search?: string): number {
  const query =
    search ?? (typeof window !== "undefined" ? window.location.search : "");
  const raw = Number(new URLSearchParams(query).get("mock_nodes"));
  if (!Number.isFinite(raw) || raw < 1) return DEFAULT_MOCK_GRAPH_SIZE;
  return Math.min(MAX_MOCK_GRAPH_SIZE, Math.floor(raw));
}

export function buildMockGraphData(
  seed = 42,
  nodeCount = DEFAULT_MOCK_GRAPH_SIZE,
  sessionIds: string[] = MOCK_SESSIONS.map((s) => s.id),
): GraphData {
  const rand = mulberry32(seed);
  const now = Date.now();

  const nodes: Entity[] = Array.from({ length: nodeCount }).map((_, i) => {
    const type = ENTITY_TYPES[Math.floor(rand() * ENTITY_TYPES.length)];
    const firstSeen = new Date(now - Math.floor(rand() * 60) * 86400000);
    const lastSeen = new Date(now - Math.floor(rand() * 10) * 86400000);
    // Each entity appears in one to three sessions.
    const sessions = new Set<string>();
    const count = 1 + Math.floor(rand() * 3);
    for (let k = 0; k < count && sessionIds.length > 0; k++) {
      sessions.add(sessionIds[Math.floor(rand() * sessionIds.length)]);
    }

    return {
      id: `entity-${i + 1}`,
      name: `${type}-${i + 1}`,
      type,
      description: `Mock ${type} entity`,
      mention_count: 1 + Math.floor(rand() * 30),
      first_seen: firstSeen.toISOString(),
      last_seen: lastSeen.toISOString(),
      aliases: [],
      session_ids: Array.from(sessions).sort(),
    };
  });

  const edges: Relationship[] = [];
  const seen = new Set<string>();
  const edgeCount = Math.max(50, Math.floor(nodeCount * 2.2));
  for (let i = 0; i < edgeCount; i++) {
    const a = nodes[Math.floor(rand() * nodes.length)];
    const b = nodes[Math.floor(rand() * nodes.length)];
    if (!a || !b || a.id === b.id) continue;
    const type = RELATIONSHIP_TYPES[Math.floor(rand() * RELATIONSHIP_TYPES.length)];
    const id = `${a.id}:${type}:${b.id}`;
    if (seen.has(id)) continue;
    seen.add(id);
    edges.push({
      id,
      source_id: a.id,
      target_id: b.id,
      type,
      confidence: Math.min(1, Math.max(0.1, rand())),
      context: "",
    });
  }

  return { nodes, edges };
}

/** The part of *graph* recorded for one session, like the backend returns. */
export function sessionSubgraph(graph: GraphData, sessionId: string): GraphData {
  const nodes = graph.nodes.filter((n) => n.session_ids?.includes(sessionId));
  const keep = new Set(nodes.map((n) => n.id));
  return {
    nodes,
    edges: graph.edges.filter((e) => keep.has(e.source_id) && keep.has(e.target_id)),
  };
}

export function buildMockEntityDetail(
  entity: Entity,
  graph: GraphData,
): EntityDetailResponse {
  const neighbours = new Set<string>([entity.id]);
  const edges = graph.edges.filter((e) => {
    if (e.source_id !== entity.id && e.target_id !== entity.id) return false;
    neighbours.add(e.source_id);
    neighbours.add(e.target_id);
    return true;
  });
  const timeline: TimelineEntry[] = (entity.session_ids ?? [])
    .map((sid) => MOCK_SESSIONS.find((s) => s.id === sid))
    .filter((s) => s !== undefined)
    .map((s) => ({
      session_id: s.id,
      session_name: s.title,
      turn_id: `${s.id}-turn-1`,
      query: s.title,
      researched_at: s.created_at,
    }))
    .sort((a, b) => a.researched_at.localeCompare(b.researched_at));

  return {
    entity,
    graph: { nodes: graph.nodes.filter((n) => neighbours.has(n.id)), edges },
    timeline,
  };
}
