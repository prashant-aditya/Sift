import type { AnalyticsResponse } from "@/lib/analytics";
import { StatTile } from "./StatTile";
import { formatDuration } from "./format";

type Props = {
  data: AnalyticsResponse["cache_stats"];
};

function clamp01(n: number): number {
  return Math.max(0, Math.min(1, n));
}

/** Small progress ring for the cache hit rate. */
function HitRing({ rate }: { rate: number }) {
  const r = 14;
  const circ = 2 * Math.PI * r;
  return (
    <svg width="36" height="36" viewBox="0 0 36 36" aria-hidden="true" className="-my-2">
      <circle cx="18" cy="18" r={r} fill="none" stroke="var(--raised)" strokeWidth="4" />
      <circle
        cx="18"
        cy="18"
        r={r}
        fill="none"
        stroke="var(--ring)"
        strokeWidth="4"
        strokeLinecap="round"
        strokeDasharray={`${(circ * rate).toFixed(1)} ${circ.toFixed(1)}`}
        transform="rotate(-90 18 18)"
      />
    </svg>
  );
}

/** Cache hit rate with average cached and fresh answer times. */
export function CacheStats({ data }: Props) {
  const rate = clamp01(data?.hit_rate ?? 0);
  const pct = Math.round(rate * 1000) / 10;
  return (
    <StatTile
      label="Cache hit rate"
      value={`${pct}%`}
      graphic={<HitRing rate={rate} />}
      sub={
        <span>
          <span className="text-foreground/80">{formatDuration(data?.avg_hit_latency_ms)}</span> cached ·{" "}
          <span className="text-foreground/80">{formatDuration(data?.avg_miss_latency_ms)}</span> fresh
        </span>
      }
    />
  );
}
