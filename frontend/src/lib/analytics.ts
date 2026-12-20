import { apiFetch } from "@/lib/api";
import { shouldUseMock } from "@/lib/mock-sse";
import { getMockAnalytics, type AnalyticsResponse } from "@/lib/mock-analytics";

export type { AnalyticsResponse } from "@/lib/mock-analytics";

/** Analytics from the backend; sample numbers only in mock mode. */
export async function fetchAnalytics(): Promise<AnalyticsResponse> {
  if (shouldUseMock()) return getMockAnalytics();
  return apiFetch<AnalyticsResponse>("/api/v1/analytics");
}

/** True when the account has no research yet, so there is nothing to chart. */
export function isEmptyAnalytics(data: AnalyticsResponse): boolean {
  return (data.total_queries ?? 0) === 0 && (data.total_sessions ?? 0) === 0;
}
