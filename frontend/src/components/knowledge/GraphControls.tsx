"use client";

import { useMemo } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Slider } from "@/components/ui/slider";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { Session } from "@/types/session";
import { ENTITY_TYPE_COLORS } from "@/lib/constants";

export interface GraphControlsValue {
  selectedSessionId: string | null;
  selectedTypes: Set<string>;
  minMentions: number;
}

export function GraphControls({
  sessions,
  types,
  value,
  maxMentions,
  onChange,
}: {
  sessions: Session[];
  types: { type: string; count: number }[];
  value: GraphControlsValue;
  maxMentions: number;
  onChange: (next: GraphControlsValue) => void;
}) {
  const typeRows = useMemo(
    () => [...types].sort((a, b) => b.count - a.count || a.type.localeCompare(b.type)),
    [types],
  );

  // Lets the trigger show the session title rather than its id.
  const sessionItems = useMemo(
    () => [
      { value: "__all__", label: "All sessions" },
      ...sessions.map((s) => ({ value: s.id, label: s.title })),
    ],
    [sessions],
  );

  const sliderMax = Math.max(1, Math.floor(maxMentions));
  const sliderValue = [Math.max(0, Math.min(sliderMax, value.minMentions))];

  return (
    <div className="space-y-4 rounded-card border bg-card p-4">
      <div className="space-y-1">
        <h2 className="text-[13px] font-semibold">Filters</h2>
        <p className="text-xs text-muted-foreground">Changes apply instantly.</p>
      </div>

      <div className="space-y-2">
        <Label className="text-xs text-muted-foreground">Session</Label>
        <Select
          items={sessionItems}
          value={value.selectedSessionId ?? "__all__"}
          onValueChange={(v) =>
            onChange({
              ...value,
              selectedSessionId: v === "__all__" ? null : v,
            })
          }
        >
          <SelectTrigger className="w-full" aria-label="Filter graph by session">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">All sessions</SelectItem>
            {sessions.map((s) => (
              <SelectItem key={s.id} value={s.id}>
                {s.title}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="space-y-2">
        <Label className="text-xs text-muted-foreground">Entity types</Label>
        <div className="flex flex-col gap-2">
          {typeRows.map(({ type, count }) => {
            const checked = value.selectedTypes.has(type);
            return (
              <label key={type} className="flex items-center gap-2 text-sm">
                <Checkbox
                  checked={checked}
                  onCheckedChange={(nextChecked) => {
                    const next = new Set(value.selectedTypes);
                    if (nextChecked) next.add(type);
                    else next.delete(type);
                    onChange({ ...value, selectedTypes: next });
                  }}
                  aria-label={`Toggle entity type ${type}`}
                />
                <span
                  className="size-2 shrink-0 rounded-full"
                  style={{ background: ENTITY_TYPE_COLORS[type]?.color ?? "var(--primary)" }}
                  aria-hidden="true"
                />
                <span className="min-w-0 flex-1 truncate capitalize">{type}</span>
                <span className="font-mono text-[11px] text-muted-foreground tabular-nums">{count}</span>
              </label>
            );
          })}
        </div>
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between gap-3">
          <Label className="text-xs text-muted-foreground">Min mentions</Label>
          <span className="text-xs text-muted-foreground">{value.minMentions}+</span>
        </div>
        <Slider
          min={0}
          max={sliderMax}
          value={sliderValue}
          onValueChange={(vals) => {
            const v = Array.isArray(vals) ? vals[0] : 0;
            onChange({ ...value, minMentions: Math.floor(v ?? 0) });
          }}
          aria-label="Minimum mention count"
        />
      </div>
    </div>
  );
}

