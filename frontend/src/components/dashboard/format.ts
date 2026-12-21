import type { AnalyticsResponse } from "@/lib/mock-analytics";

/** Formats milliseconds as "180 ms" or "8.5 s". */
export function formatDuration(ms: number | undefined | null): string {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  return `${s < 10 ? s.toFixed(1) : Math.round(s)} s`;
}

/** Percent change from `prev` to `next`, one decimal; null when there's no base. */
export function percentChange(prev: number, next: number): number | null {
  if (!Number.isFinite(prev) || !Number.isFinite(next) || prev <= 0) return null;
  return Math.round(((next - prev) / prev) * 1000) / 10;
}

/** "2026-W51" → "W51". */
export function formatWeekLabel(week: string): string {
  const match = week.match(/W(\d{1,2})$/);
  return match ? `W${match[1]}` : week;
}

/** "Peak 24 · W51" for the activity card header. */
export function activityPeak(data: AnalyticsResponse["research_by_week"]): string | null {
  if (!data.length) return null;
  const peak = data.reduce((best, d) => (d.queries > best.queries ? d : best), data[0]);
  return `Peak ${peak.queries} · ${formatWeekLabel(peak.week)}`;
}

/**
 * Recharts' ResponsiveContainer starts at -1 x -1 until it measures its box,
 * and warns on every render until then. Charts here always sit in a sized
 * box, so a 1 x 1 start is replaced on the first measurement.
 */
export const CHART_FIRST_SIZE = { width: 1, height: 1 } as const;
