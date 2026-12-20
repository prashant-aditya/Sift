"use client";

import { useId } from "react";
import type { SourceConfig } from "@/lib/constants";
import { cn } from "@/lib/utils";

/** Source icon tints that pass contrast in both themes. */
export const SOURCE_TINT: Record<string, string> = {
  duckduckgo: "text-[#d9703f] dark:text-[#ee8a5e]",
  wikipedia: "text-foreground",
  hackernews: "text-[#c76a12] dark:text-[#f29a4a]",
  arxiv: "text-[#3f5bd9] dark:text-[#9db2ff]",
  reddit: "text-[#d9541f] dark:text-[#f4845a]",
  stackoverflow: "text-[#b7791f] dark:text-[#f2b061]",
};

interface SourceChipProps {
  source: SourceConfig;
  checked: boolean;
  onToggle: () => void;
  /** "switch" in the composer (instant), "checkbox" in forms. */
  role?: "switch" | "checkbox";
  /** Accessible name; defaults to "<Name> source". */
  label?: string;
  disabled?: boolean;
  size?: "sm" | "md";
}

/**
 * A source toggle shaped like a pill. Unavailable sources (from GET /sources)
 * are dashed, can't be turned on, and carry the server's reason.
 */
export function SourceChip({
  source,
  checked,
  onToggle,
  role = "switch",
  label,
  disabled,
  size = "md",
}: SourceChipProps) {
  const reasonId = useId();
  const Icon = source.icon;
  const unavailable = source.available === false;
  const on = !unavailable && checked;
  const reason = source.unavailableReason || "not available on this server";
  return (
    <button
      type="button"
      role={role}
      aria-checked={on}
      aria-label={label ?? `${source.displayName} source`}
      aria-disabled={unavailable || undefined}
      aria-describedby={unavailable ? reasonId : undefined}
      title={unavailable ? `${source.displayName} is unavailable: ${reason}` : source.description}
      onClick={() => {
        if (!unavailable) onToggle();
      }}
      disabled={disabled}
      data-state={unavailable ? "unavailable" : on ? "on" : "off"}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border font-medium transition-colors disabled:opacity-60",
        size === "sm" ? "h-7 px-2.5 text-xs" : "h-8 px-3 text-xs",
        unavailable
          ? "cursor-not-allowed border-dashed border-border text-muted-foreground/70"
          : on
            ? "border-primary/60 bg-primary/10 text-foreground"
            : "border-border bg-transparent text-muted-foreground hover:text-foreground",
      )}
    >
      <Icon
        className={cn("size-3.5", unavailable || !on ? "opacity-60" : (SOURCE_TINT[source.name] ?? "text-orchid"))}
        aria-hidden="true"
      />
      {source.displayName}
      {unavailable && (
        <span id={reasonId} className="sr-only">
          Unavailable: {reason}
        </span>
      )}
    </button>
  );
}
