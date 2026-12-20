import { Sparkle } from "lucide-react";
import { cn } from "@/lib/utils";

/** The Sift wordmark: an orchid sparkle and "Sift" in the display serif. */
export function Wordmark({ size = 26, className }: { size?: number; className?: string }) {
  return (
    <span
      className={cn("inline-flex items-center gap-2 font-serif font-medium tracking-tight text-foreground", className)}
      style={{ fontSize: size }}
    >
      <Sparkle
        aria-hidden="true"
        className="shrink-0 text-orchid"
        style={{ width: Math.round(size * 0.62), height: Math.round(size * 0.62) }}
        strokeWidth={1.5}
      />
      Sift
    </span>
  );
}
