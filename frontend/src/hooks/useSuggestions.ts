"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { apiErrorMessage } from "@/lib/api";
import { dismissSuggestion, fetchSuggestions, refreshSuggestions } from "@/lib/suggestions";
import type { Suggestion } from "@/types/suggestion";

type Status = "loading" | "success" | "error";

/** The dashboard's suggestions: load, check for new ones, dismiss. */
export function useSuggestions() {
  const [status, setStatus] = useState<Status>("loading");
  const [suggestions, setSuggestions] = useState<Suggestion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const current = useRef<Suggestion[]>([]);
  current.current = suggestions;

  const load = useCallback(async () => {
    setStatus("loading");
    try {
      setSuggestions(await fetchSuggestions());
      setError(null);
      setStatus("success");
    } catch (e) {
      setError(apiErrorMessage(e, "Couldn't load suggestions."));
      setStatus("error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const refresh = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const next = await refreshSuggestions();
      setSuggestions(next);
      setError(null);
      setStatus("success");
      toast.success(next.length === 0 ? "Nothing to suggest yet" : "Suggestions updated");
    } catch (e) {
      toast.error(apiErrorMessage(e, "Couldn't check for suggestions."));
    } finally {
      setIsRefreshing(false);
    }
  }, []);

  const dismiss = useCallback(async (id: string) => {
    const index = current.current.findIndex((s) => s.id === id);
    if (index === -1) return;
    const item = current.current[index];
    setSuggestions((prev) => prev.filter((s) => s.id !== id));
    try {
      await dismissSuggestion(id);
    } catch (e) {
      setSuggestions((prev) => {
        if (prev.some((s) => s.id === id)) return prev;
        const next = [...prev];
        next.splice(Math.min(index, next.length), 0, item);
        return next;
      });
      toast.error(apiErrorMessage(e, "Couldn't dismiss the suggestion."));
    }
  }, []);

  return { status, suggestions, error, isRefreshing, reload: load, refresh, dismiss };
}
