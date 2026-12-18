"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { apiFetch } from "@/lib/api";
import { toSessions, type ApiSessionList } from "@/lib/sessions";
import { MOCK_SESSIONS } from "@/lib/mock-sessions";
import type { Session } from "@/types/session";

interface UseSessionReturn {
  sessions: Session[];
  isLoading: boolean;
  error: string | null;
  fetchSessions: () => Promise<void>;
  getSession: (id: string) => Session | undefined;
  archiveSession: (id: string) => Promise<void>;
  renameSession: (id: string, title: string) => Promise<void>;
}

export function useSession(): UseSessionReturn {
  const [sessions, setSessions] = useState<Session[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const hasFetched = useRef(false);

  const fetchSessions = useCallback(async () => {
    setIsLoading(true);
    setError(null);
    try {
      const data = await apiFetch<ApiSessionList>("/api/v1/sessions");
      setSessions(toSessions(data));
    } catch {
      setSessions(MOCK_SESSIONS);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    if (hasFetched.current) return;
    hasFetched.current = true;
    fetchSessions();
  }, [fetchSessions]);

  const getSession = useCallback(
    (id: string) => sessions.find((s) => s.id === id),
    [sessions],
  );

  const archiveSession = useCallback(
    async (id: string) => {
      try {
        await apiFetch(`/api/v1/sessions/${id}`, { method: "DELETE" });
      } catch {
        // mock fallback — just remove locally
      }
      setSessions((prev) => prev.filter((s) => s.id !== id));
    },
    [],
  );

  const renameSession = useCallback(
    async (id: string, title: string) => {
      try {
        await apiFetch(`/api/v1/sessions/${id}`, {
          method: "PATCH",
          body: JSON.stringify({ name: title }),
        });
      } catch {
        // mock fallback — just rename locally
      }
      setSessions((prev) =>
        prev.map((s) =>
          s.id === id ? { ...s, title, updated_at: new Date().toISOString() } : s,
        ),
      );
    },
    [],
  );

  return {
    sessions,
    isLoading,
    error,
    fetchSessions,
    getSession,
    archiveSession,
    renameSession,
  };
}
