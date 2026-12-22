import { describe, it, expect } from "vitest";
import { toSessionDetail, toSessions } from "@/lib/sessions";

const base = {
  id: "8f8e1c2a-0000-4000-8000-000000000001",
  name: "Kafka vs RabbitMQ",
  status: "active",
  created_at: "2026-04-01T10:00:00Z",
  updated_at: "2026-04-01T11:00:00Z",
};

describe("session mapping", () => {
  it("maps the backend list envelope to sessions", () => {
    const sessions = toSessions({
      data: [base],
      meta: { page: 1, per_page: 20 },
    });

    expect(sessions).toEqual([
      {
        id: base.id,
        title: "Kafka vs RabbitMQ",
        created_at: base.created_at,
        updated_at: base.updated_at,
        tags: [],
        role: "owner",
      },
    ]);
    expect(sessions[0].query_count).toBeUndefined();
  });

  it("keeps tags and the caller's role for shared sessions", () => {
    const [shared] = toSessions({
      data: [{ ...base, tags: ["scheduled"], role: "viewer" }],
      meta: { page: 1, per_page: 20 },
    });
    expect(shared.tags).toEqual(["scheduled"]);
    expect(shared.role).toBe("viewer");
  });

  it("returns an empty list for an unexpected payload", () => {
    expect(toSessions({} as never)).toEqual([]);
  });

  it("derives query count and sources from the turns", () => {
    const citation = (id: number, source_name: string) => ({
      id,
      title: `Source ${id}`,
      url: `https://example.com/${id}`,
      source_name,
      relevance_score: 0.5,
    });

    const detail = toSessionDetail({
      ...base,
      turns: [
        {
          id: "t1",
          query: "Kafka vs RabbitMQ?",
          answer: "Kafka [1], RabbitMQ [2]",
          citations: [citation(1, "wikipedia"), citation(2, "reddit")],
          metrics: { cached: false },
          created_at: base.created_at,
          updated_at: base.created_at,
        },
        {
          id: "t2",
          query: "Which is easier to run?",
          answer: "RabbitMQ [1]",
          citations: [citation(1, "reddit")],
          metrics: { agent_mode: true },
          has_trace: true,
          created_at: base.updated_at,
          updated_at: base.updated_at,
        },
      ],
    });

    expect(detail.title).toBe("Kafka vs RabbitMQ");
    expect(detail.query_count).toBe(2);
    expect(detail.sources_used).toEqual(["wikipedia", "reddit"]);
    expect(detail.turns[1]).toEqual({
      id: "t2",
      query: "Which is easier to run?",
      answer: "RabbitMQ [1]",
      citations: [citation(1, "reddit")],
      created_at: base.updated_at,
      has_trace: true,
    });
    // Answers without a saved agent trace (or from older backends).
    expect(detail.turns[0].has_trace).toBe(false);
  });
});
