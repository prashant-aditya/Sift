import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { TrendingDown, TrendingUp } from "lucide-react";
import { cn } from "@/lib/utils";

export interface StatTileProps {
  label: string;
  value: ReactNode;
  /** Short context under the value, e.g. "entities · 1,036 links". */
  sub?: ReactNode;
  /** Change in percent; shown only when it is a finite number. */
  delta?: number | null;
  /** Words after the change, e.g. "this week". */
  deltaLabel?: string;
  /** Icon in the top-right corner, or a custom graphic. */
  icon?: LucideIcon;
  graphic?: ReactNode;
  className?: string;
}

/** One measured number on the dashboard (bento stat card). */
export function StatTile({
  label,
  value,
  sub,
  delta,
  deltaLabel,
  icon: Icon,
  graphic,
  className,
}: StatTileProps) {
  const hasDelta = typeof delta === "number" && Number.isFinite(delta);
  const up = hasDelta && delta >= 0;
  return (
    <div
      data-spotlight
      className={cn(
        "flex min-w-0 flex-col gap-2.5 rounded-card border bg-card px-5 py-[18px]",
        className,
      )}
    >
      <div className="flex items-center gap-2">
        <p className="text-[13px] text-muted-foreground">{label}</p>
        <span className="ml-auto text-muted-foreground" aria-hidden="true">
          {graphic ?? (Icon ? <Icon className="size-[18px]" strokeWidth={1.5} /> : null)}
        </span>
      </div>
      <p className="text-[30px] leading-none font-medium lining-nums tabular-nums">
        {value}
      </p>
      {(sub || hasDelta) && (
        <p className="flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-muted-foreground">
          {hasDelta && (
            <span className={cn("inline-flex items-center gap-1", up ? "text-success" : "text-warning")}>
              {up ? (
                <TrendingUp className="size-3.5" aria-hidden="true" />
              ) : (
                <TrendingDown className="size-3.5" aria-hidden="true" />
              )}
              {up ? "+" : ""}
              {delta}%{deltaLabel ? ` ${deltaLabel}` : ""}
            </span>
          )}
          {hasDelta && sub && <span aria-hidden="true">·</span>}
          {sub}
        </p>
      )}
    </div>
  );
}

/** Card shell used by every dashboard panel. */
export function DashboardCard({
  title,
  meta,
  action,
  children,
  className,
}: {
  title: string;
  meta?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const id = `dash-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <section
      aria-labelledby={id}
      data-spotlight
      className={cn("min-w-0 rounded-card border bg-card p-5", className)}
    >
      <div className="mb-3.5 flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
        <h2 id={id} className="text-[15px] font-semibold">
          {title}
        </h2>
        {meta && <span className="text-xs text-muted-foreground">{meta}</span>}
        {action && <span className="ml-auto text-xs">{action}</span>}
      </div>
      {children}
    </section>
  );
}
