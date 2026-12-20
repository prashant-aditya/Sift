"use client";

import { useEffect, useMemo, useRef } from "react";
import { ExternalLink, TriangleAlert } from "lucide-react";

import { SOURCE_MAP } from "@/lib/constants";
import { cn } from "@/lib/utils";
import type { Citation, SourceStatus } from "@/types/research";

function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

interface EvidencePanelProps {
  citations: Citation[];
  sourceStatuses?: SourceStatus[];
  /** The selected source; its markers are highlighted in the answer. */
  selectedId: number | null;
  onSelect: (id: number | null) => void;
  className?: string;
  /** Hide the heading when a surrounding sheet already has one. */
  hideHeading?: boolean;
  /** The answer text, to count how often the selected source is cited. */
  answer?: string;
  /** Shown under the heading, e.g. which question the sources belong to. */
  subtitle?: string;
}

/**
 * The evidence panel: the answer's sources ranked by relevance. Selecting
 * one highlights every place it is cited; failed sources are explained.
 */
export function EvidencePanel({
  citations,
  sourceStatuses = [],
  selectedId,
  onSelect,
  className,
  hideHeading = false,
  answer,
  subtitle,
}: EvidencePanelProps) {
  const ranked = useMemo(
    () => [...citations].sort((a, b) => b.relevance_score - a.relevance_score),
    [citations],
  );
  const sourceCount = new Set(citations.map((c) => c.source_name)).size;
  const failed = sourceStatuses.filter((s) => s.status === "error");
  const itemRefs = useRef(new Map<number, HTMLLIElement>());

  // A marker clicked in the answer brings its source into view.
  useEffect(() => {
    if (selectedId == null) return;
    itemRefs.current.get(selectedId)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [selectedId]);

  return (
    <section aria-labelledby={hideHeading ? undefined : "evidence-title"} aria-label={hideHeading ? "Sources" : undefined} className={cn("flex flex-col gap-3.5", className)}>
      {!hideHeading && (
        <div>
          <h2 id="evidence-title" className="text-[15px] font-semibold">
            Sources
          </h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Sorted by relevance · {citations.length} {citations.length === 1 ? "passage" : "passages"} from {sourceCount}{" "}
            {sourceCount === 1 ? "source" : "sources"}
          </p>
          {subtitle && <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{subtitle}</p>}
        </div>
      )}

      <ol className="flex flex-col gap-2.5">
        {ranked.map((c, rank) => {
          const selected = selectedId === c.id;
          const cites = answer ? (answer.match(new RegExp(`\\[${c.id}\\]`, "g")) ?? []).length : null;
          const config = SOURCE_MAP[c.source_name];
          const Icon = config?.icon;
          return (
            <li
              key={c.id}
              id={`source-${c.id}`}
              ref={(el) => {
                if (el) itemRefs.current.set(c.id, el);
                else itemRefs.current.delete(c.id);
              }}
              className={cn(
                "group relative flex gap-3 rounded-[14px] border p-3.5 transition-colors",
                selected ? "border-primary/60 bg-primary/[0.08]" : "border-border bg-card hover:border-muted-foreground/40",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "flex size-[22px] shrink-0 items-center justify-center rounded-[7px] font-mono text-[11px]",
                  selected ? "bg-primary text-primary-foreground" : "bg-raised text-muted-foreground",
                )}
              >
                {c.id}
              </span>
              <span className="flex min-w-0 flex-1 flex-col gap-1.5">
                <button
                  type="button"
                  aria-pressed={selected}
                  aria-label={`Source ${c.id}: ${c.title}. ${selected ? "Selected" : "Highlight where it is cited"}`}
                  onClick={() => onSelect(selected ? null : c.id)}
                  className="text-left text-[13px] font-medium leading-snug text-foreground after:absolute after:inset-0 after:rounded-[14px] after:content-['']"
                >
                  <span className="line-clamp-3">{c.title}</span>
                </button>
                <span className="flex items-center gap-1.5">
                  {Icon && <Icon className="size-3 shrink-0 text-muted-foreground" aria-hidden="true" />}
                  <span className="truncate font-mono text-[10px] uppercase tracking-[0.06em] text-muted-foreground">
                    {domainOf(c.url)}
                  </span>
                </span>
                {selected && (
                  <span className="mt-1 rounded-lg border border-border bg-background/60 px-2.5 py-2 text-xs leading-relaxed text-muted-foreground">
                    <span className="font-medium text-foreground">Why it&apos;s here: </span>
                    ranked {rank + 1} of {ranked.length} by relevance ({c.relevance_score.toFixed(2)})
                    {cites != null && `, cited ${cites} ${cites === 1 ? "time" : "times"} in this answer`}.
                  </span>
                )}
              </span>
              <a
                href={c.url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open source ${c.id} in a new tab`}
                className="relative z-10 flex size-7 shrink-0 items-center justify-center self-start rounded-md text-muted-foreground transition-colors hover:bg-raised hover:text-foreground"
              >
                <ExternalLink className="size-3.5" aria-hidden="true" />
              </a>
            </li>
          );
        })}
      </ol>

      {failed.map((s) => (
        <div key={s.name} className="flex gap-2.5 rounded-[14px] border border-dashed border-border px-3.5 py-3">
          <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" />
          <span className="text-xs leading-relaxed text-muted-foreground">
            {s.displayName} didn&apos;t return results, so it isn&apos;t included.
            {s.error && <span className="mt-0.5 block">{s.error}</span>}
          </span>
        </div>
      ))}
    </section>
  );
}
