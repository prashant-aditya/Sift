"use client";

import * as React from "react";
import { CHART_FIRST_SIZE } from "./format";
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { AnalyticsResponse } from "@/lib/analytics";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import { ENTITY_TYPE_COLORS } from "@/lib/constants";

type Props = {
  data: AnalyticsResponse["top_entities"];
};

type Row = { name: string; mentions: number; type: string };

const ROW_HEIGHT = 26;
const TICK = { fontSize: 12, fill: "var(--foreground)" };

function safeType(t: unknown): string {
  return typeof t === "string" && t.trim().length ? t : "concept";
}

/** The ten most-mentioned entities, coloured by entity type (Recharts, horizontal bars). */
export function TopEntities({ data }: Props) {
  const reduceMotion = useReducedMotion();
  const rows = React.useMemo<Row[]>(
    () =>
      (data ?? []).slice(0, 10).map((e) => ({
        name: e.name,
        mentions: e.mentions,
        type: safeType(e.type),
      })),
    [data],
  );

  if (!rows.length) {
    return (
      <p className="text-sm text-muted-foreground">
        No entities yet. They appear here as your research mentions them.
      </p>
    );
  }

  const types = [...new Set(rows.map((r) => r.type))];

  return (
    <figure className="m-0">
      <div className="w-full" style={{ height: rows.length * ROW_HEIGHT + 8 }}>
        <ResponsiveContainer width="100%" height="100%" initialDimension={CHART_FIRST_SIZE}>
          <BarChart
            data={rows}
            layout="vertical"
            margin={{ top: 0, right: 8, left: 0, bottom: 0 }}
            barCategoryGap={8}
            // Recharts makes the chart a tab stop (arrow keys move the tooltip); give it a real name.
            title="Most mentioned entities"
            desc="Use the up and down arrow keys to read each entity."
          >
            <XAxis type="number" hide allowDecimals={false} />
            <YAxis
              type="category"
              dataKey="name"
              width={128}
              tick={TICK}
              tickLine={false}
              axisLine={false}
              interval={0}
              tickFormatter={(v: string) => (v.length > 18 ? `${v.slice(0, 17)}…` : v)}
            />
            <Tooltip
              cursor={{ fill: "var(--raised)", opacity: 0.6 }}
              formatter={(value, _name, p) => [`${String(value ?? "")} mentions`, safeType(p?.payload?.type)]}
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
            <Bar
              dataKey="mentions"
              radius={999}
              background={{ fill: "var(--raised)", radius: 999 }}
              isAnimationActive={!reduceMotion}
            >
              {rows.map((r) => (
                <Cell key={r.name} fill={ENTITY_TYPE_COLORS[r.type]?.color ?? "var(--primary)"} />
              ))}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
        {types.map((t) => (
          <span key={t} className="inline-flex items-center gap-1.5">
            <span
              className="size-2 rounded-full"
              style={{ background: ENTITY_TYPE_COLORS[t]?.color ?? "var(--primary)" }}
              aria-hidden="true"
            />
            {t}
          </span>
        ))}
        <span className="sr-only">
          {rows.map((r) => `${r.name}: ${r.mentions} mentions (${r.type})`).join("; ")}
        </span>
      </figcaption>
    </figure>
  );
}
