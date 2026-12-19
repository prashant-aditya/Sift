export interface Entity {
  id: string;
  name: string;
  type: string;
  description?: string;
  mention_count: number;
  first_seen: string;
  last_seen: string;
  /** Other spellings merged into this entity, e.g. "apache kafka". */
  aliases?: string[];
  /** Research sessions that mentioned this entity. */
  session_ids?: string[];
}

export interface Relationship {
  id: string;
  source_id: string;
  target_id: string;
  type: string;
  confidence: number;
  context?: string;
}

export interface GraphData {
  nodes: Entity[];
  edges: Relationship[];
}

export interface KnowledgeResult {
  entity: Entity;
  score: number;
}

/** One research turn about an entity (`GET /knowledge/entities/{name}`). */
export interface TimelineEntry {
  session_id: string;
  session_name: string;
  turn_id: string;
  query: string;
  researched_at: string;
}

export interface EntityDetailResponse {
  entity: Entity;
  graph: GraphData;
  timeline: TimelineEntry[];
}

/** A passage from past research (`GET /knowledge/recall`). */
export interface RecallHit {
  chunk_id: string;
  text: string;
  source_url: string;
  source_title: string;
  source_name: string;
  session_id: string;
  session_name: string;
  researched_at: string;
  similarity: number;
  score: number;
  matched_entities: string[];
}
