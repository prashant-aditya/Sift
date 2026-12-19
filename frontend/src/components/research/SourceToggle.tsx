"use client";

import { useId } from "react";
import { cn } from "@/lib/utils";
import type { SourceConfig } from "@/lib/constants";

interface SourceToggleProps {
  source: SourceConfig;
  active: boolean;
  onToggle: (name: string) => void;
  disabled?: boolean;
}

export function SourceToggle({
  source,
  active,
  onToggle,
  disabled,
}: SourceToggleProps) {
  const Icon = source.icon;
  const reasonId = useId();
  // The server cannot search this source (e.g. missing API key). It stays
  // focusable so keyboard and screen-reader users can hear why.
  const unavailable = source.available === false;
  const reason = source.unavailableReason || "not available on this server";
  const isOn = active && !unavailable;

  const toggle = () => {
    if (!unavailable) onToggle(source.name);
  };

  return (
    <button
      type="button"
      role="switch"
      aria-checked={isOn}
      aria-disabled={unavailable || undefined}
      aria-describedby={unavailable ? reasonId : undefined}
      aria-label={`Toggle ${source.displayName} source`}
      title={unavailable ? `${source.displayName} is unavailable: ${reason}` : source.description}
      disabled={disabled}
      data-unavailable={unavailable || undefined}
      onClick={toggle}
      onKeyDown={(e) => {
        if (e.key === " " || e.key === "Enter") {
          e.preventDefault();
          toggle();
        }
      }}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-sm font-medium",
        "min-h-[44px] sm:min-h-0",
        "transition-all duration-150 motion-reduce:transition-none",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        "disabled:pointer-events-none disabled:opacity-50",
        unavailable
          ? "cursor-not-allowed border border-dashed border-border text-muted-foreground/70"
          : "cursor-pointer",
        !unavailable &&
          (isOn
            ? "text-white shadow-sm"
            : "border border-border text-muted-foreground hover:text-foreground hover:border-foreground/30"),
      )}
      style={isOn ? { backgroundColor: source.color } : undefined}
    >
      <Icon className="size-3.5" aria-hidden="true" />
      <span className={cn(unavailable && "line-through decoration-1")}>
        {source.displayName}
      </span>
      {unavailable && (
        <span id={reasonId} className="sr-only">
          Unavailable: {reason}
        </span>
      )}
    </button>
  );
}
