import { apiFetch } from "@/lib/api";
import {
  buildMockEntityDetail,
  buildMockGraphData,
  mockGraphSize,
  sessionSubgraph,
} from "@/lib/mock-knowledge";
import { shouldUseMock } from "@/lib/mock-sse";
import type { Entity, EntityDetailResponse, GraphData } from "@/types/knowledge";

/** The user's knowledge graph, or one session's part of it. */
export async function fetchKnowledgeGraph(sessionId?: string): Promise<GraphData> {
  if (shouldUseMock()) {
    const graph = buildMockGraphData(42, mockGraphSize());
    return sessionId ? sessionSubgraph(graph, sessionId) : graph;
  }
  const path = sessionId
    ? `/api/v1/sessions/${encodeURIComponent(sessionId)}/graph`
    : "/api/v1/knowledge/graph";
  return apiFetch<GraphData>(path);
}

/**
 * Entity detail: neighbourhood and research timeline.
 * In mock mode it is derived from *graph* (the graph on screen).
 */
export async function fetchEntityDetail(
  entity: Entity,
  graph: GraphData | null,
): Promise<EntityDetailResponse> {
  if (shouldUseMock()) {
    return buildMockEntityDetail(entity, graph ?? { nodes: [entity], edges: [] });
  }
  return apiFetch<EntityDetailResponse>(
    `/api/v1/knowledge/entities/${encodeURIComponent(entity.name)}`,
  );
}
