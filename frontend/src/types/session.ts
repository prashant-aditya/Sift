import type { Citation } from "./research";

/** The signed-in user's access to a session (shared sessions: viewer/editor). */
export type SessionRole = "owner" | "editor" | "viewer";

export interface Session {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  /** Where it came from, e.g. "scheduled" for a scheduled briefing. */
  tags?: string[];
  role?: SessionRole;
  /** Unset when loaded from the session list, which has no turn data. */
  query_count?: number;
  sources_used?: string[];
}

export interface Turn {
  id: string;
  query: string;
  answer: string;
  citations: Citation[];
  created_at: string;
  /** The research agents saved a trace for this answer (Deep research). */
  has_trace?: boolean;
}

export interface SessionDetail extends Session {
  query_count: number;
  sources_used: string[];
  turns: Turn[];
}
