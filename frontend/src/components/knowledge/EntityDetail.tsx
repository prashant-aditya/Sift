"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { ExternalLink, History } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { Separator } from "@/components/ui/separator";
import { ScrollArea } from "@/components/ui/scroll-area";
import { EmptyState } from "@/components/shared/EmptyState";
import { ApiError } from "@/lib/api";
import { ENTITY_TYPE_COLORS, ROUTES } from "@/lib/constants";
import { fetchEntityDetail } from "@/lib/knowledge";
import { cn, formatDate } from "@/lib/utils";
import type { Entity, EntityDetailResponse, GraphData } from "@/types/knowledge";

/** "Dec 18, 2026", as elsewhere in the app (a full date-time wrapped in the stats grid). */
function formatDay(iso: string) {
  const d = new Date(iso);
  return Number.isNaN(d.valueOf()) ? iso : formatDate(d);
}

function neighbours(graph: GraphData, entityId: string): Entity[] {
  const ids = new Set<string>();
  for (const e of graph.edges) {
    if (e.source_id === entityId) ids.add(e.target_id);
    if (e.target_id === entityId) ids.add(e.source_id);
  }
  return graph.nodes
    .filter((n) => ids.has(n.id))
    .sort((a, b) => b.mention_count - a.mention_count || a.name.localeCompare(b.name));
}

type DetailState =
  | { status: "idle" | "loading" }
  | { status: "ready"; detail: EntityDetailResponse }
  | { status: "error"; message: string };

export function EntityDetail({
  entity,
  open,
  onOpenChange,
  graph,
  onSelectRelatedEntity,
  onClosed,
}: {
  entity: Entity | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  graph: GraphData | null;
  onSelectRelatedEntity: (entity: Entity) => void;
  /** After the sheet has closed (its exit animation done). */
  onClosed?: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState<DetailState>({ status: "idle" });
  // Focus the title when the sheet opens. The default (the first link) is
  // replaced while the details load, which left focus outside the sheet.
  const titleRef = useRef<HTMLHeadingElement>(null);

  const typeMeta = entity ? ENTITY_TYPE_COLORS[entity.type] : undefined;

  useEffect(() => {
    if (!open || !entity) return;
    let cancelled = false;
    setState({ status: "loading" });
    fetchEntityDetail(entity, graph)
      .then((detail) => {
        if (!cancelled) setState({ status: "ready", detail });
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        const message =
          err instanceof ApiError && err.status === 404
            ? "This entity is no longer in your knowledge graph."
            : "Couldn’t load the research history for this entity.";
        setState({ status: "error", message });
      });
    return () => {
      cancelled = true;
    };
    // The graph on screen only matters in mock mode; refetch per entity.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, entity]);

  const detail = state.status === "ready" ? state.detail : null;
  const shown = detail?.entity ?? entity;
  const related = useMemo(() => {
    if (!entity) return [];
    const source = detail?.graph ?? graph;
    return source ? neighbours(source, entity.id) : [];
  }, [entity, detail, graph]);
  const aliases = shown?.aliases ?? [];

  return (
    <Sheet
      open={open}
      onOpenChange={onOpenChange}
      onOpenChangeComplete={(isOpen) => {
        if (!isOpen) onClosed?.();
      }}
    >
      <SheetContent side="right" className="p-0" initialFocus={titleRef}>
        <div className="flex h-full flex-col">
          <div className="px-6 pt-6 pb-4">
            <SheetHeader>
              <SheetTitle ref={titleRef} tabIndex={-1} className="flex items-center gap-2 outline-none">
                <span className="truncate">{shown?.name ?? "Entity"}</span>
                {shown && (
                  <Badge
                    variant="secondary"
                    className={cn("border border-border bg-muted/40", typeMeta?.textClass)}
                  >
                    <span
                      className={cn("mr-1 inline-block size-2 rounded-full", typeMeta?.bgClass)}
                      aria-hidden="true"
                    />
                    {shown.type}
                  </Badge>
                )}
              </SheetTitle>
              <SheetDescription>
                {shown
                  ? "Entity details and connections across your research."
                  : "Select an entity"}
              </SheetDescription>
            </SheetHeader>
          </div>

          <Separator />

          <ScrollArea className="flex-1">
            <div className="space-y-6 px-6 py-5">
              {shown?.description && (
                <section className="space-y-2" aria-labelledby="entity-description">
                  <h3 id="entity-description" className="text-xs font-medium text-muted-foreground">
                    Description
                  </h3>
                  <p className="text-sm leading-6 text-foreground/90">{shown.description}</p>
                </section>
              )}

              {aliases.length > 0 && (
                <section className="space-y-2" aria-labelledby="entity-aliases">
                  <h3 id="entity-aliases" className="text-xs font-medium text-muted-foreground">
                    Also known as
                  </h3>
                  <div className="flex flex-wrap gap-1.5">
                    {aliases.map((a) => (
                      <Badge key={a} variant="outline">
                        {a}
                      </Badge>
                    ))}
                  </div>
                </section>
              )}

              {shown && (
                <section className="space-y-3" aria-labelledby="entity-stats">
                  <h3 id="entity-stats" className="text-xs font-medium text-muted-foreground">
                    Stats
                  </h3>
                  <dl className="grid grid-cols-2 gap-3 rounded-lg border bg-card p-3 text-sm">
                    <div>
                      <dt className="text-[11px] text-muted-foreground">Mentions</dt>
                      <dd className="mt-1 font-medium">{shown.mention_count}</dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-muted-foreground">Sessions</dt>
                      <dd className="mt-1 font-medium">{shown.session_ids?.length ?? "—"}</dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-muted-foreground">First seen</dt>
                      <dd className="mt-1">{formatDay(shown.first_seen)}</dd>
                    </div>
                    <div>
                      <dt className="text-[11px] text-muted-foreground">Last seen</dt>
                      <dd className="mt-1">{formatDay(shown.last_seen)}</dd>
                    </div>
                  </dl>
                </section>
              )}

              <section className="space-y-3" aria-labelledby="entity-timeline">
                <div className="flex items-center justify-between">
                  <h3 id="entity-timeline" className="text-xs font-medium text-muted-foreground">
                    Research timeline
                  </h3>
                  {state.status === "loading" && (
                    <span className="text-xs text-muted-foreground">Loading…</span>
                  )}
                </div>

                {state.status === "error" && (
                  <div
                    role="alert"
                    className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-700 dark:text-amber-200"
                  >
                    {state.message}
                  </div>
                )}

                {detail &&
                  (detail.timeline.length === 0 ? (
                    <EmptyState
                      compact
                      icon={History}
                      title="No research sessions yet"
                      description="Sessions that mention this entity will appear here."
                    />
                  ) : (
                    <ol className="space-y-1" aria-label="Sessions that mention this entity">
                      {detail.timeline.map((t) => (
                        <li key={t.turn_id}>
                          <Link
                            href={ROUTES.session(t.session_id)}
                            className={cn(
                              "group flex items-start justify-between gap-2 rounded-lg border bg-card px-3 py-2 text-sm",
                              "hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                            )}
                          >
                            <span className="min-w-0">
                              <span className="block truncate font-medium">{t.query}</span>
                              <span className="block truncate text-xs text-muted-foreground">
                                {t.session_name && t.session_name !== t.query
                                  ? `${t.session_name} · `
                                  : ""}
                                {formatDay(t.researched_at)}
                              </span>
                            </span>
                            <ExternalLink
                              className="mt-0.5 size-4 shrink-0 text-muted-foreground group-hover:text-foreground"
                              aria-hidden="true"
                            />
                          </Link>
                        </li>
                      ))}
                    </ol>
                  ))}
              </section>

              <section className="space-y-3" aria-labelledby="entity-related">
                <h3 id="entity-related" className="text-xs font-medium text-muted-foreground">
                  Related entities
                </h3>
                {!entity ? (
                  <div className="text-sm text-muted-foreground">No graph context loaded.</div>
                ) : related.length === 0 ? (
                  <div className="text-sm text-muted-foreground">
                    No directly connected entities.
                  </div>
                ) : (
                  <div className="space-y-1">
                    {related.slice(0, 12).map((r) => (
                      <button
                        key={r.id}
                        type="button"
                        onClick={() => onSelectRelatedEntity(r)}
                        className={cn(
                          "flex w-full items-center justify-between gap-2 rounded-lg border bg-card px-3 py-2 text-left text-sm",
                          "hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                        )}
                      >
                        <span className="truncate">{r.name}</span>
                        <span className="shrink-0 text-xs text-muted-foreground">
                          {r.mention_count} {r.mention_count === 1 ? "mention" : "mentions"}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </section>
            </div>
          </ScrollArea>

          <Separator />

          <div className="px-6 py-4">
            <Button
              className="w-full"
              disabled={!shown}
              onClick={() => {
                if (!shown) return;
                router.push(`/?q=${encodeURIComponent(shown.name)}`);
                onOpenChange(false);
              }}
            >
              Research more
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
