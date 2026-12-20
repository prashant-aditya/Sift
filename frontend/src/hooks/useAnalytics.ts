"use client";

import * as React from "react";
import { fetchAnalytics, type AnalyticsResponse } from "@/lib/analytics";
import { apiErrorMessage } from "@/lib/api";

type State =
  | { status: "idle" | "loading"; data: null; error: null }
  | { status: "success"; data: AnalyticsResponse; error: null }
  | { status: "error"; data: null; error: string };

export function useAnalytics() {
  const [state, setState] = React.useState<State>({
    status: "idle",
    data: null,
    error: null,
  });

  const load = React.useCallback(async () => {
    setState({ status: "loading", data: null, error: null });
    try {
      const data = await fetchAnalytics();
      setState({ status: "success", data, error: null });
    } catch (e) {
      setState({
        status: "error",
        data: null,
        error: apiErrorMessage(e, "Couldn't load your analytics."),
      });
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  return { ...state, reload: load };
}

