"use client";

import * as React from "react";
import type { AnalyticsResponse } from "@/lib/analytics";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import { CHART_FIRST_SIZE, formatWeekLabel } from "./format";

import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

type Props = {
  data: AnalyticsResponse["research_by_week"];
};

const TICK = { fontFamily: "var(--font-mono)", fontSize: 10, fill: "var(--muted-foreground)" };

/** Researches per week as an area chart (Recharts, loaded only on /dashboard). */
export function ActivityChart({ data }: Props) {
  const reduceMotion = useReducedMotion();
  const peak = data.reduce((best, d) => (d.queries > best.queries ? d : best), data[0] ?? { week: "", queries: 0 });
  const total = data.reduce((sum, d) => sum + d.queries, 0);
  return (
    <figure className="m-0">
      <div className="h-56 w-full">
        <ResponsiveContainer width="100%" height="100%" initialDimension={CHART_FIRST_SIZE}>
          <AreaChart
            data={data}
            margin={{ top: 8, right: 8, left: -12, bottom: 0 }}
            // Recharts makes the chart a tab stop (arrow keys move the tooltip); give it a real name.
            title="Researches per week"
            desc="Use the left and right arrow keys to read each week."
          >
            <defs>
              <linearGradient id="activity-fill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="var(--ring)" stopOpacity={0.35} />
                <stop offset="100%" stopColor="var(--ring)" stopOpacity={0} />
              </linearGradient>
            </defs>
            <CartesianGrid stroke="var(--raised)" vertical={false} />
            <XAxis
              dataKey="week"
              tickFormatter={formatWeekLabel}
              tick={TICK}
              tickLine={false}
              axisLine={false}
              interval="preserveStartEnd"
              minTickGap={16}
            />
            <YAxis tick={TICK} tickLine={false} axisLine={false} width={36} allowDecimals={false} />
            <Tooltip
              formatter={(value) => [String(value ?? ""), "Researches"]}
              labelFormatter={(label) => `Week ${formatWeekLabel(String(label ?? ""))}`}
              cursor={{ stroke: "var(--border)" }}
              contentStyle={{
                background: "var(--popover)",
                borderColor: "var(--border)",
                color: "var(--popover-foreground)",
                borderRadius: 12,
                fontSize: 12,
              }}
              itemStyle={{ color: "var(--popover-foreground)" }}
              labelStyle={{ color: "var(--muted-foreground)" }}
            />
            <Area
              type="monotone"
              dataKey="queries"
              stroke="var(--orchid)"
              strokeWidth={2}
              fill="url(#activity-fill)"
              isAnimationActive={!reduceMotion}
              activeDot={{ r: 4, fill: "var(--orchid)", stroke: "var(--card)" }}
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="sr-only">
        {`${total} researches over the last ${data.length} weeks; the busiest week was ${formatWeekLabel(peak.week)} with ${peak.queries}.`}
      </figcaption>
    </figure>
  );
}
