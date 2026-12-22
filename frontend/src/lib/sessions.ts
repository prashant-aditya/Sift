import type { Citation } from "@/types/research";
import type { Session, SessionDetail, SessionRole, Turn } from "@/types/session";

/** Fired on `window` when the session list may have changed (e.g. a
 * research run saved a new session); `useSession` reloads on it. */
export const SESSIONS_CHANGED_EVENT = "sift:sessions-changed";

export function notifySessionsChanged(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(SESSIONS_CHANGED_EVENT));
}

/** `GET /api/v1/sessions` item, as returned by the backend. */
export interface ApiSessionListItem {
  id: string;
  name: string;
  status: string;
  tags?: string[];
  role?: SessionRole;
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
  has_trace?: boolean;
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
    tags: item.tags ?? [],
    role: item.role ?? "owner",
  };
}

export function toSessions(res: ApiSessionList): Session[] {
  return Array.isArray(res?.data) ? res.data.map(toSession) : [];
}

/** Largest page the backend serves (`per_page` ≤ 100). */
export const SESSIONS_PAGE_SIZE = 100;
/** Stop after this many pages, so a huge history can't stall the app. */
export const SESSIONS_MAX_PAGES = 10;

/**
 * Every session the user can open (own and shared), newest first. The backend
 * pages the list, and its default page is only 20, so the sidebar, Library and
 * graph filter would otherwise lose older sessions.
 */
export async function fetchAllSessions(
  get: (path: string) => Promise<ApiSessionList>,
): Promise<Session[]> {
  const all: Session[] = [];
  const seen = new Set<string>();
  for (let page = 1; page <= SESSIONS_MAX_PAGES; page++) {
    const res = await get(
      `/api/v1/sessions?include_shared=true&per_page=${SESSIONS_PAGE_SIZE}&page=${page}`,
    );
    const batch = toSessions(res);
    for (const s of batch) {
      if (!seen.has(s.id)) {
        seen.add(s.id);
        all.push(s);
      }
    }
    if (batch.length < SESSIONS_PAGE_SIZE) break;
  }
  return all;
}

export function toSessionDetail(res: ApiSessionDetail): SessionDetail {
  const turns: Turn[] = (res.turns ?? []).map((t) => ({
    id: t.id,
    query: t.query,
    answer: t.answer,
    citations: t.citations ?? [],
    created_at: t.created_at,
    has_trace: Boolean(t.has_trace),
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
