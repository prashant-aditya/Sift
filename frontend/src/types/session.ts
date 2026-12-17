import type { Citation } from "./research";

export interface Session {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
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
}

export interface SessionDetail extends Session {
  query_count: number;
  sources_used: string[];
  turns: Turn[];
}
