import type { Citation } from "@/types/research";
import type { Session, SessionDetail, Turn } from "@/types/session";

/** `GET /api/v1/sessions` item, as returned by the backend. */
export interface ApiSessionListItem {
  id: string;
  name: string;
  status: string;
  created_at: string;
  updated_at: string;
}

/** `GET /api/v1/sessions` response, as returned by the backend. */
export interface ApiSessionList {
  data: ApiSessionListItem[];
  meta: { page: number; per_page: number };
}

interface ApiTurn {
  id: string;
  query: string;
  answer: string;
  citations: Citation[];
  metrics: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

/** `GET /api/v1/sessions/{id}` response, as returned by the backend. */
export interface ApiSessionDetail extends ApiSessionListItem {
  turns: ApiTurn[];
}

/** The list endpoint carries no turn data, so counts are left unset. */
export function toSession(item: ApiSessionListItem): Session {
  return {
    id: item.id,
    title: item.name,
    created_at: item.created_at,
    updated_at: item.updated_at,
  };
}

export function toSessions(res: ApiSessionList): Session[] {
  return Array.isArray(res?.data) ? res.data.map(toSession) : [];
}

export function toSessionDetail(res: ApiSessionDetail): SessionDetail {
  const turns: Turn[] = (res.turns ?? []).map((t) => ({
    id: t.id,
    query: t.query,
    answer: t.answer,
    citations: t.citations ?? [],
    created_at: t.created_at,
  }));

  const sourcesUsed = new Set<string>();
  for (const turn of turns) {
    for (const c of turn.citations) {
      if (c.source_name) sourcesUsed.add(c.source_name);
    }
  }

  return {
    ...toSession(res),
    query_count: turns.length,
    sources_used: [...sourcesUsed],
    turns,
  };
}
