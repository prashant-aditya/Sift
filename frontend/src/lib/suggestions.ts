import {
  CircleHelp,
  Clock,
  GitCompare,
  Lightbulb,
  TrendingUp,
  type LucideIcon,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { shouldUseMock } from "@/lib/mock-sse";
import type { Suggestion, SuggestionType } from "@/types/suggestion";

export const SUGGESTION_TYPES: Record<SuggestionType, { label: string; icon: LucideIcon }> = {
  knowledge_gap: { label: "Knowledge gap", icon: CircleHelp },
  stale_knowledge: { label: "Needs an update", icon: Clock },
  incomplete_comparison: { label: "Unfinished comparison", icon: GitCompare },
  trending: { label: "Trending", icon: TrendingUp },
};

export function suggestionType(type: string): { label: string; icon: LucideIcon } {
  return SUGGESTION_TYPES[type as SuggestionType] ?? { label: "Suggestion", icon: Lightbulb };
}

/** "Research now": the home page runs the suggestion and streams the answer. */
export function suggestionHref(s: { id: string; suggested_query: string }): string {
  const params = new URLSearchParams({ suggestion: s.id, q: s.suggested_query });
  return `${ROUTES.home}?${params.toString()}`;
}

export function executeSuggestionPath(id: string): string {
  return `/api/v1/suggestions/${encodeURIComponent(id)}/execute`;
}

/** Where the dashboard lists suggestions (the bell links here). */
export const SUGGESTIONS_ANCHOR = "suggestions";

const day = 24 * 60 * 60 * 1000;
const at = (daysAgo: number) => new Date(Date.now() - daysAgo * day).toISOString();

/** Sample suggestions, only in mock mode. */
export const MOCK_SUGGESTIONS: Suggestion[] = [
  {
    id: "mock-suggestion-stale",
    type: "stale_knowledge",
    title: "Catch up on kubernetes",
    reasoning:
      "You last researched \u201ckubernetes\u201d 46 days ago. Tools like this change quickly: there may be new releases, deprecations or better practices since.",
    suggested_query:
      "What has changed in kubernetes since November 2026? Latest releases, notable changes and current best practices.",
    status: "pending",
    entities: ["kubernetes"],
    source_url: null,
    session_id: null,
    created_at: at(1),
    executed_at: null,
  },
  {
    id: "mock-suggestion-compare",
    type: "incomplete_comparison",
    title: "Compare kafka and rabbitmq",
    reasoning:
      "You researched \u201ckafka\u201d and \u201crabbitmq\u201d in separate sessions, and both come up as alternatives to \u201cactivemq\u201d, but you haven't compared them side by side.",
    suggested_query: "kafka vs rabbitmq: how do they compare, and when should you use each?",
    status: "pending",
    entities: ["kafka", "rabbitmq"],
    source_url: null,
    session_id: null,
    created_at: at(1),
    executed_at: null,
  },
  {
    id: "mock-suggestion-gap",
    type: "knowledge_gap",
    title: "Explore vector clocks",
    reasoning:
      "Your research mentions \u201cvector clocks\u201d 4 times, but your knowledge graph links it to only one other topic, \u201ccrdt\u201d. Exploring it would connect it to what you already know.",
    suggested_query:
      "vector clocks: how does it work, how does it relate to crdt, and what else is it commonly used with?",
    status: "pending",
    entities: ["vector clocks"],
    source_url: null,
    session_id: null,
    created_at: at(1),
    executed_at: null,
  },
  {
    id: "mock-suggestion-trending",
    type: "trending",
    title: "In the news: rust",
    reasoning:
      "\u201cRust in the Linux kernel, two years on\u201d is on the Hacker News front page and mentions \u201crust\u201d, which comes up 6 times in your research.",
    suggested_query: "What's new with rust? Recent discussion: Rust in the Linux kernel, two years on",
    status: "pending",
    entities: ["rust"],
    source_url: "https://news.ycombinator.com/",
    session_id: null,
    created_at: at(2),
    executed_at: null,
  },
];

export async function fetchSuggestions(): Promise<Suggestion[]> {
  if (shouldUseMock()) return MOCK_SUGGESTIONS;
  const data = await apiFetch<Suggestion[]>("/api/v1/suggestions");
  return Array.isArray(data) ? data : [];
}

/** Look through the knowledge graph now instead of waiting for Monday. */
export async function refreshSuggestions(): Promise<Suggestion[]> {
  if (shouldUseMock()) return MOCK_SUGGESTIONS;
  const data = await apiFetch<Suggestion[]>("/api/v1/suggestions/refresh", { method: "POST" });
  return Array.isArray(data) ? data : [];
}

export async function dismissSuggestion(id: string): Promise<void> {
  if (shouldUseMock()) return;
  await apiFetch<void>(`/api/v1/suggestions/${encodeURIComponent(id)}/dismiss`, {
    method: "POST",
  });
}
