import { Library, Network } from "lucide-react";
import type { AnalyticsResponse } from "@/lib/analytics";
import { StatTile } from "./StatTile";
import { percentChange } from "./format";

type Props = {
  totalSessions?: AnalyticsResponse["total_sessions"];
  graph?: AnalyticsResponse["knowledge_graph_stats"];
  byWeek?: AnalyticsResponse["knowledge_by_week"];
};

/** Two stat tiles: saved sessions, and the knowledge graph's size with its weekly growth. */
export function KnowledgeStats({ totalSessions, graph, byWeek }: Props) {
  const nodes = graph?.nodes ?? 0;
  const edges = graph?.edges ?? 0;
  const series = (byWeek ?? []).slice(-12);
  const growth =
    series.length >= 2 ? percentChange(series.at(-2)?.nodes ?? 0, series.at(-1)?.nodes ?? 0) : null;

  return (
    <>
      <StatTile
        label="Sessions"
        value={(totalSessions ?? 0).toLocaleString()}
        icon={Library}
        sub="saved research sessions"
      />
      <StatTile
        label="Knowledge graph"
        value={nodes.toLocaleString()}
        icon={Network}
        delta={growth}
        deltaLabel="this week"
        sub={`entities · ${edges.toLocaleString()} links`}
      />
    </>
  );
}
