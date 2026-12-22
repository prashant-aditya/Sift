/** Research the proactive agent suggests from your knowledge graph
 * (`GET /api/v1/suggestions`). */
export type SuggestionType =
  | "knowledge_gap"
  | "stale_knowledge"
  | "incomplete_comparison"
  | "trending";

export type SuggestionStatus = "pending" | "executed" | "dismissed" | "expired";

export interface Suggestion {
  id: string;
  type: SuggestionType | (string & {});
  title: string;
  /** Why it is suggested, from your own research. */
  reasoning: string;
  /** What "Research now" asks. */
  suggested_query: string;
  status: SuggestionStatus | (string & {});
  /** The knowledge-graph topics it is about. */
  entities: string[];
  /** Trending suggestions: the story that mentions your topic. */
  source_url: string | null;
  /** The session running it created. */
  session_id: string | null;
  created_at: string;
  executed_at: string | null;
}
