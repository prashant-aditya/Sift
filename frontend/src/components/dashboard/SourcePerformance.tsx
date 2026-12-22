"use client";

import * as React from "react";
import { ArrowDown, ArrowUp, ArrowUpDown, Globe, TriangleAlert } from "lucide-react";
import { SOURCE_MAP } from "@/lib/constants";
import type { AnalyticsResponse, CircuitBreakerStatus } from "@/lib/mock-analytics";
import { cn } from "@/lib/utils";
import { formatDuration } from "./format";

type SortKey = "source" | "success" | "latency";
type SortDir = "asc" | "desc";

type Props = {
  data: AnalyticsResponse["source_performance"];
};

type Row = {
  name: string;
  displayName: string;
  Icon: React.ComponentType<{ className?: string; style?: React.CSSProperties }>;
  color?: string;
  avgLatencyMs: number;
  successRate: number; // 0..1
  circuit: CircuitBreakerStatus | "unknown";
};

const EXTRA_NAMES: Record<string, string> = { stackoverflow: "Stack Overflow" };

function displayName(name: string): string {
  return (
    SOURCE_MAP[name]?.displayName ??
    EXTRA_NAMES[name] ??
    name.replace(/[_-]+/g, " ").replace(/\b\w/g, (c) => c.toUpperCase())
  );
}

const CIRCUIT: Record<Row["circuit"], { label: string; title: string; className: string }> = {
  closed: { label: "Up", title: "Circuit breaker closed: searched as normal", className: "text-success" },
  half_open: {
    label: "Recovering",
    title: "Circuit breaker half-open: trying again after failures",
    className: "text-warning",
  },
  open: {
    label: "Paused",
    title: "Circuit breaker open: skipped until it recovers",
    className: "text-destructive",
  },
  unknown: { label: "—", title: "No circuit breaker data", className: "text-muted-foreground" },
};


function compare(a: Row, b: Row, key: SortKey): number {
  switch (key) {
    case "source":
      return a.displayName.localeCompare(b.displayName);
    case "latency":
      return a.avgLatencyMs - b.avgLatencyMs;
    case "success":
      return a.successRate - b.successRate;
  }
}

function pct(n: number): string {
  return `${Math.round(n * 1000) / 10}%`;
}

/** Average success across sources, as a ring. */
function SuccessRing({ rate }: { rate: number }) {
  const r = 46;
  const circ = 2 * Math.PI * r;
  return (
    <figure className="relative m-0 mx-auto size-[104px] shrink-0">
      <svg width="104" height="104" viewBox="0 0 120 120" aria-hidden="true">
        <circle cx="60" cy="60" r={r} fill="none" stroke="var(--raised)" strokeWidth="12" />
        <circle
          cx="60"
          cy="60"
          r={r}
          fill="none"
          stroke="var(--ring)"
          strokeWidth="12"
          strokeLinecap="round"
          strokeDasharray={`${(circ * rate).toFixed(1)} ${circ.toFixed(1)}`}
          transform="rotate(-90 60 60)"
        />
      </svg>
      <figcaption className="absolute inset-0 flex flex-col items-center justify-center">
        <span className="text-[19px] font-medium tabular-nums">{pct(rate)}</span>
        <span className="text-[10px] text-muted-foreground">avg success</span>
      </figcaption>
    </figure>
  );
}

function SortHeader({
  label,
  column,
  sortKey,
  sortDir,
  onSort,
  align = "left",
}: {
  label: string;
  column: SortKey;
  sortKey: SortKey;
  sortDir: SortDir;
  onSort: (key: SortKey) => void;
  align?: "left" | "right";
}) {
  const active = sortKey === column;
  const Icon = !active ? ArrowUpDown : sortDir === "asc" ? ArrowUp : ArrowDown;
  return (
    <th
      scope="col"
      aria-sort={active ? (sortDir === "asc" ? "ascending" : "descending") : "none"}
      className={cn("pb-2 font-normal", align === "right" ? "text-right" : "text-left")}
    >
      <button
        type="button"
        onClick={() => onSort(column)}
        className={cn(
          "meta-label inline-flex items-center gap-1 rounded-sm hover:text-foreground",
          active && "text-foreground",
        )}
      >
        {label}
        <Icon className={cn("size-3", !active && "opacity-50")} aria-hidden="true" />
      </button>
    </th>
  );
}

/** Per-source success rate, average time and circuit-breaker state (sortable). */
export function SourcePerformance({ data }: Props) {
  const [sortKey, setSortKey] = React.useState<SortKey>("success");
  const [sortDir, setSortDir] = React.useState<SortDir>("desc");

  const rows = React.useMemo<Row[]>(
    () =>
      Object.entries(data).map(([name, perf]) => {
        const config = SOURCE_MAP[name];
        return {
          name,
          displayName: displayName(name),
          Icon: (config?.icon ?? Globe) as Row["Icon"],
          color: config?.color,
          avgLatencyMs: perf?.avg_latency_ms ?? 0,
          successRate: perf?.success_rate ?? 0,
          circuit: perf?.circuit_breaker ?? "unknown",
        };
      }),
    [data],
  );

  const maxLatency = Math.max(1, ...rows.map((r) => r.avgLatencyMs || 0));
  const average = rows.length ? rows.reduce((sum, r) => sum + r.successRate, 0) / rows.length : 0;

  const sorted = React.useMemo(() => {
    const copy = [...rows];
    copy.sort((a, b) => {
      const base = compare(a, b, sortKey);
      return sortDir === "asc" ? base : -base;
    });
    return copy;
  }, [rows, sortKey, sortDir]);

  const onSort = (key: SortKey) => {
    if (key === sortKey) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(key);
      setSortDir(key === "success" ? "desc" : "asc");
    }
  };

  const paused = rows.filter((r) => r.circuit === "open").map((r) => r.displayName);
  const recovering = rows.filter((r) => r.circuit === "half_open").map((r) => r.displayName);
  const weak = rows
    .filter((r) => r.circuit === "closed" && r.successRate < 0.9)
    .map((r) => r.displayName);

  if (!rows.length) {
    return <p className="text-sm text-muted-foreground">No source searches recorded yet.</p>;
  }

  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-4">
        <div className="min-w-0 flex-[1_1_280px] overflow-x-auto">
          <table className="w-full border-separate border-spacing-0 text-[13px]">
            <caption className="sr-only">Source health: success rate and average time per source, sortable by column</caption>
            <thead>
              <tr>
                <SortHeader label="Source" column="source" {...{ sortKey, sortDir, onSort }} />
                <SortHeader label="Success" column="success" align="right" {...{ sortKey, sortDir, onSort }} />
                <SortHeader label="Time" column="latency" align="right" {...{ sortKey, sortDir, onSort }} />
              </tr>
            </thead>
            <tbody>
              {sorted.map((r) => {
                const circuit = CIRCUIT[r.circuit];
                const ratio = Math.max(0.04, Math.min(1, r.avgLatencyMs / maxLatency));
                return (
                  <tr key={r.name}>
                    <th scope="row" className="py-[7px] pr-3 text-left font-normal">
                      <span className="inline-flex items-center gap-2 whitespace-nowrap">
                        <r.Icon className="size-3.5 shrink-0" style={{ color: r.color }} aria-hidden="true" />
                        {r.displayName}
                        {r.circuit === "closed" || r.circuit === "unknown" ? null : (
                          <span title={circuit.title} className={cn("inline-flex", circuit.className)}>
                            <span className="size-1.5 rounded-full bg-current" aria-hidden="true" />
                            <span className="sr-only">(circuit breaker: {circuit.label.toLowerCase()})</span>
                          </span>
                        )}
                      </span>
                    </th>
                    <td
                      className={cn(
                        "py-[7px] pl-2 text-right font-mono text-xs tabular-nums",
                        r.successRate < 0.9 ? "text-warning" : "text-foreground",
                      )}
                    >
                      {pct(r.successRate)}
                    </td>
                    <td className="py-[7px] pl-3 text-right font-mono text-xs text-muted-foreground tabular-nums">
                      <span className="inline-flex items-center justify-end gap-2 whitespace-nowrap">
                        <span className="hidden h-1 w-10 overflow-hidden rounded-full bg-raised sm:block" aria-hidden="true">
                          <span
                            className="block h-full rounded-full bg-primary"
                            style={{ width: `${Math.round(ratio * 100)}%` }}
                          />
                        </span>
                        {formatDuration(r.avgLatencyMs)}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <SuccessRing rate={average} />
      </div>
      {(paused.length > 0 || recovering.length > 0 || weak.length > 0) && (
        <p className="mt-3 flex items-start gap-2 text-xs text-muted-foreground">
          <TriangleAlert className="mt-px size-3.5 shrink-0 text-warning" aria-hidden="true" />
          <span>
            {paused.length > 0 && `${paused.join(", ")} paused after repeated failures; Sift skips ${paused.length > 1 ? "them" : "it"} until ${paused.length > 1 ? "they recover" : "it recovers"}. `}
            {recovering.length > 0 && `${recovering.join(", ")} ${recovering.length > 1 ? "are" : "is"} recovering after failures. `}
            {weak.length > 0 && `${weak.join(", ")} often ${weak.length > 1 ? "fail or time out" : "fails or times out"}.`}
          </span>
        </p>
      )}
    </div>
  );
}
