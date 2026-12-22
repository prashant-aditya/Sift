"use client";

import { useCallback, useEffect, useState } from "react";
import { apiErrorMessage } from "@/lib/api";
import { fetchAgentTrace } from "@/lib/agent-trace";
import { shouldUseMock } from "@/lib/mock-sse";
import type { TurnTrace } from "@/types/agent";

interface UseAgentTraceOptions {
  /** Load only while the trace is on screen. */
  enabled: boolean;
  sessionId?: string | null;
  /** The saved answer; without it only `fallback` can be shown. */
  turnId?: string | null;
  /** A trace built from the run's live events, shown when nothing was
   * saved (signed out, mock mode) or the saved one can't be loaded. */
  fallback?: TurnTrace | null;
}

interface UseAgentTraceReturn {
  /** `null` when the answer has no trace. */
  trace: TurnTrace | null;
  isLoading: boolean;
  error: string | null;
  retry: () => void;
}

interface Loaded {
  key: string;
  trace: TurnTrace | null;
  error: string | null;
}

/**
 * The agent trace of one answer, from `GET /sessions/{id}/turns/{turn_id}/trace`.
 * A 404 (no agent ran, or the answer predates traces) gives `null`.
 */
export function useAgentTrace({
  enabled,
  sessionId,
  turnId,
  fallback = null,
}: UseAgentTraceOptions): UseAgentTraceReturn {
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  // In mock mode a live run's own events are the trace.
  const fetchable = Boolean(sessionId && turnId) && !(shouldUseMock() && fallback);
  const key = enabled && fetchable ? `${sessionId}:${turnId}:${attempt}` : null;

  useEffect(() => {
    if (!key || !sessionId || !turnId) return;
    let cancelled = false;
    fetchAgentTrace(sessionId, turnId).then(
      (trace) => {
        if (!cancelled) setLoaded({ key, trace, error: null });
      },
      (err: unknown) => {
        if (!cancelled) {
          setLoaded({
            key,
            trace: null,
            error: apiErrorMessage(err, "Couldn't load the agent trace."),
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [key, sessionId, turnId]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  if (!enabled) return { trace: null, isLoading: false, error: null, retry };
  if (!key) return { trace: fallback, isLoading: false, error: null, retry };
  if (loaded?.key !== key) return { trace: null, isLoading: true, error: null, retry };
  const trace = loaded.trace ?? fallback;
  return { trace, isLoading: false, error: trace ? null : loaded.error, retry };
}
