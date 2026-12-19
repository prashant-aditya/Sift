import type { Session } from "@/types/session";

/** Sample sessions for mock mode and demos. */
export const MOCK_SESSIONS: Session[] = [
  {
    id: "s-001",
    title: "Transformer architecture deep dive",
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    query_count: 3,
    sources_used: ["arxiv", "wikipedia"],
  },
  {
    id: "s-002",
    title: "React Server Components vs SSR",
    created_at: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 1 * 60 * 60 * 1000).toISOString(),
    query_count: 5,
    sources_used: ["duckduckgo", "reddit", "hackernews"],
  },
  {
    id: "s-003",
    title: "Rust vs Go for backend services",
    created_at: new Date(Date.now() - 24 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 20 * 60 * 60 * 1000).toISOString(),
    query_count: 2,
    sources_used: ["hackernews", "reddit"],
  },
  {
    id: "s-004",
    title: "PostgreSQL indexing strategies",
    created_at: new Date(Date.now() - 30 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 28 * 60 * 60 * 1000).toISOString(),
    query_count: 4,
    sources_used: ["duckduckgo", "wikipedia"],
  },
  {
    id: "s-005",
    title: "WebSocket vs SSE for real-time",
    created_at: new Date(Date.now() - 3 * 24 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 3 * 24 * 60 * 60 * 1000).toISOString(),
    query_count: 1,
    sources_used: ["duckduckgo"],
  },
  {
    id: "s-006",
    title: "Kubernetes autoscaling patterns",
    created_at: new Date(Date.now() - 5 * 24 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 5 * 24 * 60 * 60 * 1000).toISOString(),
    query_count: 6,
    sources_used: ["duckduckgo", "reddit", "hackernews"],
  },
  {
    id: "s-007",
    title: "LLM fine-tuning techniques comparison",
    created_at: new Date(Date.now() - 10 * 24 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 9 * 24 * 60 * 60 * 1000).toISOString(),
    query_count: 8,
    sources_used: ["arxiv", "hackernews", "reddit"],
  },
  {
    id: "s-008",
    title: "CSS Container Queries adoption",
    created_at: new Date(Date.now() - 15 * 24 * 60 * 60 * 1000).toISOString(),
    updated_at: new Date(Date.now() - 14 * 24 * 60 * 60 * 1000).toISOString(),
    query_count: 2,
    sources_used: ["duckduckgo", "hackernews"],
  },
];

