"use client";

import { useState, useCallback, useEffect, useRef } from "react";
import { toast } from "sonner";
import { apiErrorMessage, apiFetch } from "@/lib/api";
import {
  SESSIONS_CHANGED_EVENT,
  toSessions,
  type ApiSessionList,
} from "@/lib/sessions";
import { MOCK_SESSIONS } from "@/lib/mock-sessions";
import { shouldUseMock } from "@/lib/mock-sse";
import { useAuth } from "@/hooks/useAuth";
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

/**
 * The signed-in user's sessions. Signed out there are none (no request is
 * made); sample sessions appear only in mock mode (`NEXT_PUBLIC_USE_MOCK`).
 */
export function useSession(): UseSessionReturn {
  const mock = shouldUseMock();
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [sessions, setSessions] = useState<Session[]>(() => (mock ? MOCK_SESSIONS : []));
  const [isLoading, setIsLoading] = useState(!mock);
  const [error, setError] = useState<string | null>(null);
  const fetchedFor = useRef<boolean | null>(null);

  const fetchSessions = useCallback(async () => {
    if (mock) {
      setSessions(MOCK_SESSIONS);
      setIsLoading(false);
      return;
    }
    setIsLoading(true);
    setError(null);
    try {
      // Own sessions plus those shared with this user (each carries `role`).
      const data = await apiFetch<ApiSessionList>("/api/v1/sessions?include_shared=true");
      setSessions(toSessions(data));
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't load your sessions."));
      setSessions([]);
    } finally {
      setIsLoading(false);
    }
  }, [mock]);

  // Load once per sign-in state; clear on sign-out.
  useEffect(() => {
    if (mock || authLoading) return;
    if (fetchedFor.current === isAuthenticated) return;
    fetchedFor.current = isAuthenticated;
    if (isAuthenticated) {
      void fetchSessions();
    } else {
      setSessions([]);
      setError(null);
      setIsLoading(false);
    }
  }, [mock, authLoading, isAuthenticated, fetchSessions]);

  // A finished research run or a change elsewhere on the page.
  useEffect(() => {
    if (mock || !isAuthenticated) return;
    const refresh = () => void fetchSessions();
    window.addEventListener(SESSIONS_CHANGED_EVENT, refresh);
    return () => window.removeEventListener(SESSIONS_CHANGED_EVENT, refresh);
  }, [mock, isAuthenticated, fetchSessions]);

  const getSession = useCallback(
    (id: string) => sessions.find((s) => s.id === id),
    [sessions],
  );

  const archiveSession = useCallback(
    async (id: string) => {
      const before = sessions;
      setSessions((prev) => prev.filter((s) => s.id !== id));
      if (mock) return;
      try {
        await apiFetch(`/api/v1/sessions/${encodeURIComponent(id)}`, { method: "DELETE" });
        toast.success("Session archived");
      } catch (e) {
        setSessions(before);
        toast.error("Couldn't archive the session", { description: apiErrorMessage(e) });
      }
    },
    [mock, sessions],
  );

  const renameSession = useCallback(
    async (id: string, title: string) => {
      const before = sessions;
      setSessions((prev) =>
        prev.map((s) =>
          s.id === id ? { ...s, title, updated_at: new Date().toISOString() } : s,
        ),
      );
      if (mock) return;
      try {
        await apiFetch(`/api/v1/sessions/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: JSON.stringify({ name: title }),
        });
        toast.success("Session renamed");
      } catch (e) {
        setSessions(before);
        toast.error("Couldn't rename the session", { description: apiErrorMessage(e) });
      }
    },
    [mock, sessions],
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
