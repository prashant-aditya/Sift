"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchKnowledgeGraph } from "@/lib/knowledge";
import type { GraphData } from "@/types/knowledge";

/** Performance mark set when graph data arrives; the renderer marks the first frame. */
export const GRAPH_DATA_MARK = "sift:graph-data";
export const GRAPH_DRAWN_MARK = "sift:graph-drawn";

export interface UseKnowledgeOptions {
  sessionId?: string;
  enabled?: boolean;
}

export function useKnowledge(options: UseKnowledgeOptions = {}) {
  const { sessionId, enabled = true } = options;

  const [graphData, setGraphData] = useState<GraphData | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const requestIdRef = useRef(0);

  const fetchGraph = useCallback(async () => {
    if (!enabled) return;

    const reqId = ++requestIdRef.current;
    setIsLoading(true);
    setError(null);

    try {
      const data = await fetchKnowledgeGraph(sessionId);
      if (requestIdRef.current !== reqId) return;
      if (typeof performance !== "undefined") {
        performance.clearMarks(GRAPH_DATA_MARK);
        performance.clearMarks(GRAPH_DRAWN_MARK);
        performance.mark(GRAPH_DATA_MARK);
      }
      setGraphData(data);
    } catch (err) {
      if (requestIdRef.current !== reqId) return;
      setError(err);
      setGraphData(null);
    } finally {
      if (requestIdRef.current === reqId) {
        setIsLoading(false);
      }
    }
  }, [enabled, sessionId]);

  useEffect(() => {
    void fetchGraph();
  }, [fetchGraph]);

  return {
    graphData,
    isLoading,
    error,
    refetch: fetchGraph,
  };
}
