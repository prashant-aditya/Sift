"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Filter, List, Network, RefreshCw, SearchX } from "lucide-react";
import { GRAPH_DRAWN_MARK, useKnowledge } from "@/hooks/useKnowledge";
import { ENTITY_TYPE_COLORS } from "@/lib/constants";
import { formatRelativeTime } from "@/lib/utils";
import { Button, buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useSession } from "@/hooks/useSession";
import { EntityDetail } from "@/components/knowledge/EntityDetail";
import { GraphControls, type GraphControlsValue } from "@/components/knowledge/GraphControls";
import { GraphLegend } from "@/components/knowledge/GraphLegend";
import { EmptyState } from "@/components/shared/EmptyState";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import Link from "next/link";
import { ApiError } from "@/lib/api";
import { ROUTES } from "@/lib/constants";
import { shouldUseMock } from "@/lib/mock-sse";
import type { Entity, GraphData } from "@/types/knowledge";

import * as d3 from "d3";

/** Marks the first drawn frame of a graph (for the <1 s render check). */
function markGraphDrawn(el: HTMLElement | null) {
  if (!el || el.dataset.graphReady === "true") return;
  el.dataset.graphReady = "true";
  if (
    typeof performance !== "undefined" &&
    performance.getEntriesByName(GRAPH_DRAWN_MARK).length === 0
  ) {
    performance.mark(GRAPH_DRAWN_MARK);
  }
}

export function entityLabel(entity: Pick<Entity, "name" | "type">): string {
  return `Entity ${entity.name}, ${entity.type}`;
}

type SimNode = Entity & {
  x?: number;
  y?: number;
  vx?: number;
  vy?: number;
  fx?: number | null;
  fy?: number | null;
};

type SimLink = {
  source: SimNode | string;
  target: SimNode | string;
  type: string;
  confidence: number;
};

function normalizeGraphData(graph: GraphData): { nodes: SimNode[]; links: SimLink[] } {
  const nodes: SimNode[] = graph.nodes.map((n) => ({ ...n }));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const links: SimLink[] = graph.edges
    .map((e) => {
      const s = byId.get(e.source_id);
      const t = byId.get(e.target_id);
      if (!s || !t) return null;
      return {
        source: s,
        target: t,
        type: e.type,
        confidence: e.confidence,
      };
    })
    .filter(Boolean) as SimLink[];

  return { nodes, links };
}

type GraphView = "full" | "session" | "neighborhood";

function buildAdjacency(links: SimLink[]) {
  const neighbors = new Map<string, Set<string>>();
  for (const l of links) {
    const s = (l.source as SimNode).id ?? String(l.source);
    const t = (l.target as SimNode).id ?? String(l.target);
    if (!neighbors.has(s)) neighbors.set(s, new Set());
    if (!neighbors.has(t)) neighbors.set(t, new Set());
    neighbors.get(s)!.add(t);
    neighbors.get(t)!.add(s);
  }
  return neighbors;
}

function computeNeighborhoodIds(
  rootId: string,
  neighbors: Map<string, Set<string>>,
  hops: 1 | 2,
): Set<string> {
  const keep = new Set<string>();
  keep.add(rootId);
  let frontier = new Set<string>([rootId]);

  for (let i = 0; i < hops; i++) {
    const next = new Set<string>();
    for (const id of frontier) {
      const ns = neighbors.get(id);
      if (!ns) continue;
      for (const n of ns) {
        if (!keep.has(n)) next.add(n);
        keep.add(n);
      }
    }
    frontier = next;
  }

  return keep;
}

function filterGraphForView(
  graph: GraphData,
  view: GraphView,
  selectedEntityId: string | null,
): GraphData {
  if (view === "session") {
    // Data source already scopes by sessionId when provided.
    // If sessionId is absent, treat as full graph (toggle still functions without breaking).
    return graph;
  }

  if (view !== "neighborhood" || !selectedEntityId) return graph;

  const { nodes, links } = normalizeGraphData(graph);
  const adjacency = buildAdjacency(links);
  const keepIds = computeNeighborhoodIds(selectedEntityId, adjacency, 2);

  const filteredNodes = nodes.filter((n) => keepIds.has(n.id));
  const keepNode = new Set(filteredNodes.map((n) => n.id));
  const filteredEdges = graph.edges.filter(
    (e) => keepNode.has(e.source_id) && keepNode.has(e.target_id),
  );

  return { nodes: filteredNodes, edges: filteredEdges };
}

function nodeRadius(n: Entity): number {
  // Keep radii stable across datasets while reflecting mention_count.
  const clamped = Math.max(1, Math.min(50, n.mention_count));
  return 6 + Math.sqrt(clamped) * 1.6;
}

function nodeColor(type: string): string {
  return ENTITY_TYPE_COLORS[type]?.color ?? "#64748b";
}

function edgeOpacity(confidence: number): number {
  const c = Number.isFinite(confidence) ? confidence : 0.5;
  return Math.max(0.12, Math.min(0.9, c));
}

function useResizeObserver<T extends HTMLElement>() {
  const ref = useRef<T | null>(null);
  const [rect, setRect] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;

    const ro = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const cr = entry.contentRect;
      setRect({
        width: Math.max(0, Math.floor(cr.width)),
        height: Math.max(0, Math.floor(cr.height)),
      });
    });

    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  return { ref, rect };
}

function KnowledgeGraphSvgRenderer({
  graph,
  onNodeClick,
  onNodeHover,
  hoveredId,
}: {
  graph: GraphData;
  onNodeClick: (entity: Entity) => void;
  onNodeHover: (entityId: string | null) => void;
  hoveredId: string | null;
}) {
  const { ref: containerRef, rect } = useResizeObserver<HTMLDivElement>();
  const svgRef = useRef<SVGSVGElement | null>(null);
  // Read when the layout is (re)built; hover itself restyles in place so the
  // simulation is not restarted on every pointer move.
  const hoveredIdRef = useRef(hoveredId);
  useEffect(() => {
    hoveredIdRef.current = hoveredId;
  }, [hoveredId]);

  const { nodes, links } = useMemo(() => normalizeGraphData(graph), [graph]);

  useEffect(() => {
    let mounted = true;
    let simulation: import("d3").Simulation<SimNode, undefined> | null = null;
    if (containerRef.current) delete containerRef.current.dataset.graphReady;

    async function run() {
      if (!svgRef.current) return;
      if (rect.width <= 0 || rect.height <= 0) return;
      if (nodes.length === 0) return;

      if (!mounted) return;

      const svg = d3.select(svgRef.current) as import("d3-selection").Selection<
        SVGSVGElement,
        unknown,
        null,
        undefined
      >;
      svg.selectAll("*").remove();

      svg
        .attr("viewBox", `0 0 ${rect.width} ${rect.height}`)
        .attr(
          "aria-label",
          `Knowledge graph with ${nodes.length} entities and ${links.length} relationships. Arrow keys move between entities.`,
        );

      const g = svg.append("g");

      const zoom = d3
        .zoom<SVGSVGElement, unknown>()
        .scaleExtent([0.25, 4])
        .on("zoom", (event) => {
          g.attr("transform", event.transform.toString());
        });

      svg.call(zoom);

      // Edges
      const link = g
        .append("g")
        .attr("stroke", "rgba(148, 163, 184, 0.6)")
        .attr("stroke-linecap", "round")
        .selectAll("line")
        .data(links)
        .join("line")
        .attr("stroke-width", (d: SimLink) => 1 + d.confidence * 1.8)
        .attr("opacity", (d: SimLink) => edgeOpacity(d.confidence));

      // Edge labels
      const linkLabel = g
        .append("g")
        .selectAll("text")
        .data(links)
        .join("text")
        .attr("font-size", 10)
        .attr("class", "fill-muted-foreground")
        .attr("pointer-events", "none")
        .attr("text-anchor", "middle")
        // Relationship names show only around the hovered entity, as on the design board.
        .attr("opacity", 0)
        .text((d: SimLink) => d.type);

      // Nodes
      const nodeLayer = g
        .append("g")
        .attr("fill-opacity", 1)
        .selectAll<SVGCircleElement, SimNode>("circle")
        .data(nodes, (d: SimNode) => d.id)
        .join("circle")
        .attr("r", (d: SimNode) => nodeRadius(d))
        .attr("fill", (d: SimNode) => nodeColor(d.type))
        .attr("fill-opacity", 0.95)
        .attr("class", "stroke-background")
        .attr("stroke-width", 1)
        .attr("cursor", "pointer")
        .attr("role", "button")
        .attr("aria-label", (d: SimNode) => entityLabel(d));

      // Keyboard: the graph is one tab stop. Arrow keys move between entities,
      // most mentioned first; Home and End jump to either end.
      const keyOrder = [...nodes].sort((a, b) => b.mention_count - a.mention_count);
      const keyIndex = new Map(keyOrder.map((n, i) => [n.id, i]));
      const setTabStop = (id: string | undefined) =>
        nodeLayer.attr("tabindex", (d: SimNode) => (d.id === id ? 0 : -1));
      setTabStop(keyOrder[0]?.id);

      nodeLayer
        .append("title")
        .text((d: SimNode) => `${d.name} • ${d.type} • mentions: ${d.mention_count}`);

      // Node labels
      const nodeLabel = g
        .append("g")
        .selectAll("text")
        .data(nodes)
        .join("text")
        .attr("font-size", 11)
        .attr("class", "fill-foreground")
        .attr("pointer-events", "none")
        .attr("text-anchor", "middle")
        .text((d: SimNode) => d.name);

      const adjacency = buildAdjacency(links);

      function isNeighbor(a: string, b: string) {
        return adjacency.get(a)?.has(b) ?? false;
      }

      function updateHoverStyles(hoverId: string | null) {
        if (!hoverId) {
          nodeLayer.attr("opacity", 1);
          link.attr("opacity", (d: SimLink) => edgeOpacity(d.confidence));
          linkLabel.attr("opacity", 0);
          nodeLabel.attr("opacity", 1);
          return;
        }

        nodeLayer.attr("opacity", (d: SimNode) => (d.id === hoverId || isNeighbor(hoverId, d.id) ? 1 : 0.15));
        nodeLabel.attr("opacity", (d: SimNode) => (d.id === hoverId || isNeighbor(hoverId, d.id) ? 1 : 0.12));

        link.attr("opacity", (d: SimLink) => {
          const s = (d.source as SimNode).id;
          const t = (d.target as SimNode).id;
          const active = s === hoverId || t === hoverId || (s && t && isNeighbor(hoverId, s) && isNeighbor(hoverId, t));
          return active ? Math.min(1, edgeOpacity(d.confidence) + 0.25) : 0.08;
        });

        linkLabel.attr("opacity", (d: SimLink) => {
          const s = (d.source as SimNode).id;
          const t = (d.target as SimNode).id;
          return s === hoverId || t === hoverId ? 1 : 0;
        });
      }

      nodeLayer
        .on("pointerenter", (_: unknown, d: SimNode) => {
          onNodeHover(d.id);
          updateHoverStyles(d.id);
        })
        .on("pointerleave", () => {
          onNodeHover(null);
          updateHoverStyles(null);
        })
        .on("click", (_: unknown, d: SimNode) => {
          onNodeClick(d);
        })
        .on("keydown", (event: KeyboardEvent, d: SimNode) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            onNodeClick(d);
            return;
          }
          const i = keyIndex.get(d.id) ?? 0;
          const target =
            event.key === "ArrowRight" || event.key === "ArrowDown"
              ? i + 1
              : event.key === "ArrowLeft" || event.key === "ArrowUp"
                ? i - 1
                : event.key === "Home"
                  ? 0
                  : event.key === "End"
                    ? keyOrder.length - 1
                    : null;
          if (target === null) return;
          event.preventDefault();
          const next = keyOrder[(target + keyOrder.length) % keyOrder.length];
          setTabStop(next.id);
          nodeLayer.filter((n: SimNode) => n.id === next.id).node()?.focus();
        })
        // A focused entity shows its relationships, as hovering does.
        .on("focus", (_: unknown, d: SimNode) => {
          setTabStop(d.id);
          onNodeHover(d.id);
          updateHoverStyles(d.id);
        })
        .on("blur", () => {
          onNodeHover(null);
          updateHoverStyles(null);
        });

      const collide = d3
        .forceCollide<SimNode>()
        .radius((d) => nodeRadius(d) + 8)
        .strength(0.9);

      const charge = d3.forceManyBody<SimNode>().strength(-160);

      const center = d3.forceCenter(rect.width / 2, rect.height / 2);

      const linkForce = d3
        .forceLink<SimNode, SimLink>(links)
        .id((d) => d.id)
        .distance((d) => 70 + (1 - d.confidence) * 60)
        .strength((d) => 0.25 + d.confidence * 0.45);

      simulation = d3
        .forceSimulation<SimNode>(nodes)
        .force("link", linkForce)
        .force("charge", charge)
        .force("center", center)
        .force("collide", collide)
        .alpha(1)
        .alphaDecay(0.06);

      const drag = d3
        .drag<SVGCircleElement, SimNode>()
        .on("start", (event, d) => {
          event.sourceEvent?.stopPropagation?.();
          if (!event.active) simulation?.alphaTarget(0.25).restart();
          d.fx = d.x ?? rect.width / 2;
          d.fy = d.y ?? rect.height / 2;
        })
        .on("drag", (event, d) => {
          d.fx = event.x;
          d.fy = event.y;
        })
        .on("end", (event, d) => {
          if (!event.active) simulation?.alphaTarget(0);
          d.fx = null;
          d.fy = null;
        });

      nodeLayer.call(drag);

      const draw = () => {
        // Note: link data uses object refs (SimNode).
        link
          .attr("x1", (d: SimLink) => (d.source as SimNode).x ?? 0)
          .attr("y1", (d: SimLink) => (d.source as SimNode).y ?? 0)
          .attr("x2", (d: SimLink) => (d.target as SimNode).x ?? 0)
          .attr("y2", (d: SimLink) => (d.target as SimNode).y ?? 0);

        linkLabel
          .attr(
            "x",
            (d: SimLink) => (((d.source as SimNode).x ?? 0) + ((d.target as SimNode).x ?? 0)) / 2,
          )
          .attr(
            "y",
            (d: SimLink) => (((d.source as SimNode).y ?? 0) + ((d.target as SimNode).y ?? 0)) / 2,
          );

        nodeLabel
          .attr("x", (d: SimNode) => d.x ?? 0)
          .attr("y", (d: SimNode) => (d.y ?? 0) + nodeRadius(d) + 12);

        nodeLayer
          .attr("cx", (d: SimNode) => d.x ?? 0)
          .attr("cy", (d: SimNode) => d.y ?? 0);

        markGraphDrawn(containerRef.current);
      };

      // Dragging restarts the simulation, so this stays on with reduced motion too.
      simulation.on("tick", draw);
      if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
        // Reduced motion: work out the final layout first, then draw it once.
        simulation.stop();
        simulation.tick(Math.ceil(Math.log(simulation.alphaMin()) / Math.log(1 - simulation.alphaDecay())));
        draw();
      }

      updateHoverStyles(hoveredIdRef.current);
    }

    void run();

    return () => {
      mounted = false;
      simulation?.stop();
    };
  }, [nodes, links, rect.width, rect.height, onNodeClick, onNodeHover, containerRef]);

  return (
    <div
      ref={containerRef}
      data-testid="knowledge-graph"
      data-renderer="svg"
      className={cn(
        "relative h-[70vh] min-h-[420px] w-full overflow-hidden",
      )}
    >
      <svg ref={svgRef} className="h-full w-full" role="group" />
    </div>
  );
}

function KnowledgeGraphCanvasRenderer({
  graph,
  onNodeClick,
  onNodeHover,
  hoveredId,
}: {
  graph: GraphData;
  onNodeClick: (entity: Entity) => void;
  onNodeHover: (entityId: string | null) => void;
  hoveredId: string | null;
}) {
  const { ref: containerRef, rect } = useResizeObserver<HTMLDivElement>();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const { nodes, links } = useMemo(() => normalizeGraphData(graph), [graph]);

  const hoveredIdRef = useRef<string | null>(null);
  const draggingRef = useRef<{ id: string; offsetX: number; offsetY: number } | null>(null);
  const transformRef = useRef<{ x: number; y: number; k: number }>({ x: 0, y: 0, k: 1 });
  const needsRedrawRef = useRef(true);
  const scheduleDrawRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    hoveredIdRef.current = hoveredId;
    // Redraw even after the layout has settled and ticks have stopped.
    scheduleDrawRef.current?.();
  }, [hoveredId]);

  useEffect(() => {
    let mounted = true;
    let simulation: import("d3").Simulation<SimNode, undefined> | null = null;
    let rafId: number | null = null;
    const canvasEl = canvasRef.current;
    const disposers: Array<() => void> = [];
    if (containerRef.current) delete containerRef.current.dataset.graphReady;

    async function run() {
      if (!canvasEl) return;
      if (rect.width <= 0 || rect.height <= 0) return;
      if (nodes.length === 0) return;

      if (!mounted) return;

      const canvas = canvasEl;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      const context = ctx;

      const dpr = typeof window !== "undefined" ? window.devicePixelRatio ?? 1 : 1;
      canvas.width = Math.floor(rect.width * dpr);
      canvas.height = Math.floor(rect.height * dpr);
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
      context.setTransform(dpr, 0, 0, dpr, 0, 0);

      const adjacency = buildAdjacency(links);

      function worldPoint(clientX: number, clientY: number) {
        const bounds = canvas.getBoundingClientRect();
        const sx = clientX - bounds.left;
        const sy = clientY - bounds.top;
        const t = transformRef.current;
        return { x: (sx - t.x) / t.k, y: (sy - t.y) / t.k };
      }

      function pickNode(x: number, y: number) {
        // Linear scan is fine for ~200 nodes.
        let best: SimNode | null = null;
        let bestDist2 = Infinity;
        for (const n of nodes) {
          const nx = n.x ?? 0;
          const ny = n.y ?? 0;
          const r = nodeRadius(n) + 2;
          const dx = nx - x;
          const dy = ny - y;
          const d2 = dx * dx + dy * dy;
          if (d2 <= r * r && d2 < bestDist2) {
            best = n;
            bestDist2 = d2;
          }
        }
        return best;
      }

      function draw() {
        needsRedrawRef.current = false;

        context.clearRect(0, 0, rect.width, rect.height);
        context.save();

        const t = transformRef.current;
        context.translate(t.x, t.y);
        context.scale(t.k, t.k);

        const hoverId = hoveredIdRef.current;
        const isNeighbor = (a: string, b: string) => adjacency.get(a)?.has(b) ?? false;

        // Links
        for (const l of links) {
          const s = l.source as SimNode;
          const tg = l.target as SimNode;
          const sx = s.x ?? 0;
          const sy = s.y ?? 0;
          const tx = tg.x ?? 0;
          const ty = tg.y ?? 0;

          let alpha = edgeOpacity(l.confidence);
          if (hoverId) {
            const active = s.id === hoverId || tg.id === hoverId || isNeighbor(hoverId, s.id) || isNeighbor(hoverId, tg.id);
            alpha = active ? Math.min(1, alpha + 0.3) : 0.06;
          }

          context.strokeStyle = `rgba(148,163,184,${alpha})`;
          context.lineWidth = 1 + l.confidence * 1.6;
          context.beginPath();
          context.moveTo(sx, sy);
          context.lineTo(tx, ty);
          context.stroke();
        }

        // Nodes
        for (const n of nodes) {
          const x = n.x ?? 0;
          const y = n.y ?? 0;
          const r = nodeRadius(n);
          let alpha = 0.95;
          if (hoverId && n.id !== hoverId && !isNeighbor(hoverId, n.id)) alpha = 0.18;

          context.beginPath();
          context.arc(x, y, r, 0, Math.PI * 2);
          const fill = nodeColor(n.type);
          context.fillStyle = fill.replace("rgb(", "rgba(").replace(")", `,${alpha})`);
          if (!context.fillStyle.includes("rgba(")) {
            context.fillStyle = fill;
            context.globalAlpha = alpha;
          }
          context.fill();
          context.globalAlpha = 1;

          context.strokeStyle = "rgba(15,23,42,0.55)";
          context.lineWidth = 1;
          context.stroke();
        }

        // Labels (only hovered node + neighbors for performance)
        if (hoverId) {
          context.font = "12px ui-sans-serif, system-ui, -apple-system";
          const labelColor = containerRef.current
            ? getComputedStyle(containerRef.current).color
            : "rgb(100,116,139)";
          context.textAlign = "center";
          context.textBaseline = "top";
          for (const n of nodes) {
            if (n.id !== hoverId && !isNeighbor(hoverId, n.id)) continue;
            const x = n.x ?? 0;
            const y = (n.y ?? 0) + nodeRadius(n) + 10;
            context.fillStyle = labelColor;
            context.fillText(n.name, x, y);
          }
        }

        context.restore();
        markGraphDrawn(containerRef.current);

        if (needsRedrawRef.current) {
          rafId = requestAnimationFrame(draw);
        }
      }

      function scheduleDraw() {
        needsRedrawRef.current = true;
        if (rafId == null) {
          rafId = requestAnimationFrame(() => {
            rafId = null;
            draw();
          });
        }
      }
      scheduleDrawRef.current = scheduleDraw;
      disposers.push(() => {
        if (scheduleDrawRef.current === scheduleDraw) scheduleDrawRef.current = null;
      });

      const collide = d3
        .forceCollide<SimNode>()
        .radius((d) => nodeRadius(d) + 8)
        .strength(0.9);

      const charge = d3.forceManyBody<SimNode>().strength(-160);
      const center = d3.forceCenter(rect.width / 2, rect.height / 2);

      const linkForce = d3
        .forceLink<SimNode, SimLink>(links)
        .id((d) => d.id)
        .distance((d) => 70 + (1 - d.confidence) * 60)
        .strength((d) => 0.25 + d.confidence * 0.45);

      simulation = d3
        .forceSimulation<SimNode>(nodes)
        .force("link", linkForce)
        .force("charge", charge)
        .force("center", center)
        .force("collide", collide)
        .alpha(1)
        .alphaDecay(0.06);

      simulation.on("tick", scheduleDraw);
      if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
        // Reduced motion: work out the final layout first, then draw it once.
        simulation.stop();
        simulation.tick(Math.ceil(Math.log(simulation.alphaMin()) / Math.log(1 - simulation.alphaDecay())));
        scheduleDraw();
      }

      const zoom = d3
        .zoom<HTMLCanvasElement, unknown>()
        .scaleExtent([0.25, 4])
        .on("zoom", (event) => {
          transformRef.current = { x: event.transform.x, y: event.transform.y, k: event.transform.k };
          scheduleDraw();
        });

      d3.select(canvas).call(zoom);

      // Center initial view.
      const initial = d3.zoomIdentity.translate(rect.width * 0.15, rect.height * 0.1).scale(1);
      d3.select(canvas).call(zoom.transform, initial);

      const handlePointerMove = (ev: PointerEvent) => {
        const p = worldPoint(ev.clientX, ev.clientY);
        const dragging = draggingRef.current;
        if (dragging && simulation) {
          const node = nodes.find((n) => n.id === dragging.id);
          if (node) {
            node.fx = p.x + dragging.offsetX;
            node.fy = p.y + dragging.offsetY;
            simulation.alphaTarget(0.25).restart();
          }
          scheduleDraw();
          return;
        }

        const picked = pickNode(p.x, p.y);
        const nextHover = picked?.id ?? null;
        if (nextHover !== hoveredIdRef.current) {
          onNodeHover(nextHover);
        }
      };

      const handlePointerDown = (ev: PointerEvent) => {
        const p = worldPoint(ev.clientX, ev.clientY);
        const picked = pickNode(p.x, p.y);
        if (!picked) return;
        const nx = picked.x ?? 0;
        const ny = picked.y ?? 0;
        draggingRef.current = { id: picked.id, offsetX: nx - p.x, offsetY: ny - p.y };
        picked.fx = nx;
        picked.fy = ny;
        canvas.setPointerCapture(ev.pointerId);
      };

      const handlePointerUp = (ev: PointerEvent) => {
        const dragging = draggingRef.current;
        if (!dragging) return;
        const node = nodes.find((n) => n.id === dragging.id);
        if (node) {
          node.fx = null;
          node.fy = null;
        }
        draggingRef.current = null;
        simulation?.alphaTarget(0);
        scheduleDraw();
        try {
          canvas.releasePointerCapture(ev.pointerId);
        } catch {
          // no-op
        }
      };

      const handleClick = (ev: MouseEvent) => {
        const p = worldPoint(ev.clientX, ev.clientY);
        const picked = pickNode(p.x, p.y);
        if (picked) onNodeClick(picked);
      };

      const listeners: Array<[string, EventListener]> = [
        ["pointermove", handlePointerMove as EventListener],
        ["pointerdown", handlePointerDown as EventListener],
        ["pointerup", handlePointerUp as EventListener],
        ["pointercancel", handlePointerUp as EventListener],
        ["click", handleClick as EventListener],
      ];
      for (const [name, fn] of listeners) canvas.addEventListener(name, fn);
      disposers.push(() => {
        for (const [name, fn] of listeners) canvas.removeEventListener(name, fn);
        d3.select(canvas).on(".zoom", null);
      });

      scheduleDraw();
    }

    void run();

    return () => {
      mounted = false;
      simulation?.stop();
      if (rafId != null) cancelAnimationFrame(rafId);
      // Detach listeners in place: React keeps managing this same element.
      for (const dispose of disposers) dispose();
    };
  }, [nodes, links, rect.width, rect.height, onNodeClick, onNodeHover, containerRef]);

  return (
    <div
      ref={containerRef}
      data-testid="knowledge-graph"
      data-renderer="canvas"
      className={cn(
        "relative h-[70vh] min-h-[420px] w-full overflow-hidden text-foreground",
      )}
    >
      <canvas
        ref={canvasRef}
        className="h-full w-full"
        role="img"
        aria-label={`Knowledge graph with ${nodes.length} entities and ${links.length} relationships`}
      />
    </div>
  );
}

export interface KnowledgeGraphProps {
  sessionId?: string;
}

function loadErrorMessage(error: unknown): { title: string; description: string } {
  if (error instanceof ApiError && error.status === 401) {
    return {
      title: "Sign in to see your knowledge graph",
      description: "Your graph is built from the research you run while signed in.",
    };
  }
  return {
    title: "Couldn’t load the knowledge graph",
    description: "The server didn’t respond. Check your connection and try again.",
  };
}

export function KnowledgeGraph({ sessionId }: KnowledgeGraphProps) {
  const [view, setView] = useState<GraphView>(sessionId ? "session" : "full");
  // Graph picture or an accessible, keyboard-friendly table of the same entities.
  const [layout, setLayout] = useState<"graph" | "list">("graph");
  const [selectedEntityId, setSelectedEntityId] = useState<string | null>(null);
  const [selectedEntity, setSelectedEntity] = useState<Entity | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [filtersOpen, setFiltersOpen] = useState(false);

  const { sessions } = useSession();

  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(
    sessionId ?? null,
  );
  // Types the user unchecked; types that appear later stay visible.
  const [hiddenTypes, setHiddenTypes] = useState<Set<string>>(() => new Set());
  const [minMentions, setMinMentions] = useState(0);

  const effectiveSessionId =
    view === "session" ? selectedSessionId ?? sessionId : undefined;
  const { graphData, isLoading, error, refetch } = useKnowledge({ sessionId: effectiveSessionId });

  const typeCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const n of graphData?.nodes ?? []) {
      counts.set(n.type, (counts.get(n.type) ?? 0) + 1);
    }
    return Array.from(counts.entries()).map(([type, count]) => ({ type, count }));
  }, [graphData]);

  const maxMentions = useMemo(() => {
    let m = 0;
    for (const n of graphData?.nodes ?? []) m = Math.max(m, n.mention_count);
    return m;
  }, [graphData]);

  const selectedTypes = useMemo(
    () => new Set(typeCounts.map((t) => t.type).filter((t) => !hiddenTypes.has(t))),
    [typeCounts, hiddenTypes],
  );

  // The selection only shapes the neighbourhood view. Elsewhere, selecting an
  // entity must not make a new graph: that would restart the layout and drop
  // keyboard focus from the selected node.
  const neighbourhoodOf = view === "neighborhood" ? selectedEntityId : null;
  const filteredGraph = useMemo(() => {
    if (!graphData) return null;
    const base = filterGraphForView(graphData, view, neighbourhoodOf);

    const keepNodes = base.nodes.filter(
      (n) => !hiddenTypes.has(n.type) && n.mention_count >= minMentions,
    );
    const keep = new Set(keepNodes.map((n) => n.id));
    const keepEdges = base.edges.filter(
      (e) => keep.has(e.source_id) && keep.has(e.target_id),
    );

    return { nodes: keepNodes, edges: keepEdges };
  }, [graphData, view, neighbourhoodOf, hiddenTypes, minMentions]);

  // What opened the entity sheet. Base UI returns focus only to HTML
  // elements, so a graph node (SVG) gets it back here when the sheet closes.
  const detailOpenerRef = useRef<HTMLElement | SVGElement | null>(null);

  const handleNodeClick = useCallback((entity: Entity) => {
    const active = document.activeElement;
    detailOpenerRef.current =
      active instanceof HTMLElement || active instanceof SVGElement ? active : null;
    setSelectedEntityId(entity.id);
    setSelectedEntity(entity);
    setDetailOpen(true);
  }, []);

  const handleDetailClosed = useCallback(() => {
    const opener = detailOpenerRef.current;
    detailOpenerRef.current = null;
    if (!opener?.isConnected) return;
    // Base UI handles HTML openers; step in for SVG ones, or when focus was lost.
    const lost = !document.activeElement || document.activeElement === document.body;
    if (opener instanceof SVGElement || lost) opener.focus();
  }, []);

  const handleNodeHover = useCallback((id: string | null) => {
    setHoveredId(id);
  }, []);

  const handleSelectRelatedEntity = useCallback(
    (entity: Entity) => {
      setSelectedEntityId(entity.id);
      setSelectedEntity(entity);
      setDetailOpen(true);
      const onScreen = graphData?.nodes.some((n) => n.id === entity.id) ?? false;
      if (onScreen) {
        setView("neighborhood");
      } else {
        // A neighbour outside this session's graph: switch to the full graph.
        setSelectedSessionId(sessionId ?? null);
        setView("full");
      }
    },
    [graphData, sessionId],
  );

  const showAllSessions = useCallback(() => {
    setSelectedSessionId(null);
    setView("full");
  }, []);

  const handleControlsChange = useCallback(
    (next: GraphControlsValue) => {
      if (next.selectedSessionId !== selectedSessionId) {
        setSelectedSessionId(next.selectedSessionId);
        setView(next.selectedSessionId ? "session" : "full");
      }
      setHiddenTypes(
        new Set(typeCounts.map((t) => t.type).filter((t) => !next.selectedTypes.has(t))),
      );
      setMinMentions(next.minMentions);
    },
    [selectedSessionId, typeCounts],
  );

  if (isLoading && !graphData) {
    return (
      <div className="rounded-xl border bg-card p-6" role="status">
        <p className="text-sm text-muted-foreground">Loading knowledge graph…</p>
      </div>
    );
  }

  if (!graphData) {
    const message = loadErrorMessage(error);
    return (
      <EmptyState
        icon={AlertTriangle}
        title={message.title}
        description={message.description}
        action={
          <Button variant="secondary" size="sm" onClick={() => void refetch()}>
            <RefreshCw className="size-4" />
            Retry
          </Button>
        }
      />
    );
  }

  if (graphData.nodes.length === 0 && view === "full") {
    return (
      <EmptyState
        icon={Network}
        title="Start researching to build your knowledge graph"
        description="Once you run a few sessions while signed in, the technologies, concepts and relationships they mention will appear here."
        action={
          <Link href={ROUTES.home} className={cn(buttonVariants({ variant: "secondary" }))}>
            Go to research
          </Link>
        }
      />
    );
  }

  const shownGraph = filteredGraph ?? graphData;
  const controlsValue: GraphControlsValue = {
    selectedSessionId: view === "session" ? selectedSessionId ?? sessionId ?? null : null,
    selectedTypes,
    minMentions,
  };

  return (
    <div className="space-y-3">
      {shouldUseMock() && (
        <p className="text-xs text-muted-foreground">
          Demo data: mock mode is on, so this graph is generated, not loaded from your research.
        </p>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[280px_minmax(0,1fr)] lg:items-start">
        <div className="hidden lg:block">
          <GraphControls
            sessions={sessions}
            types={typeCounts}
            maxMentions={maxMentions}
            value={controlsValue}
            onChange={handleControlsChange}
          />
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div
              className="inline-flex flex-wrap gap-1 rounded-full border border-border bg-card p-1"
              role="group"
              aria-label="Graph view"
            >
              <Button
                variant={view === "full" ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={view === "full"}
                onClick={showAllSessions}
              >
                Full
              </Button>
              <Button
                variant={view === "session" ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={view === "session"}
                onClick={() => setView("session")}
                disabled={(selectedSessionId ?? sessionId) == null}
                title={
                  (selectedSessionId ?? sessionId) == null
                    ? "Pick a session to view a session-scoped graph"
                    : undefined
                }
              >
                Session
              </Button>
              <Button
                variant={view === "neighborhood" ? "secondary" : "ghost"}
                size="sm"
                aria-pressed={view === "neighborhood"}
                onClick={() => setView("neighborhood")}
                disabled={!selectedEntityId}
                title={!selectedEntityId ? "Select an entity first" : undefined}
              >
                Neighborhood
              </Button>
            </div>

            <div className="flex items-center gap-2">
              <div role="group" aria-label="Show as" className="inline-flex gap-1 rounded-full border border-border bg-card p-1">
                <Button
                  variant={layout === "graph" ? "secondary" : "ghost"}
                  size="sm"
                  aria-pressed={layout === "graph"}
                  onClick={() => setLayout("graph")}
                  className="rounded-full"
                >
                  <Network className="size-3.5" aria-hidden="true" />
                  Graph
                </Button>
                <Button
                  variant={layout === "list" ? "secondary" : "ghost"}
                  size="sm"
                  aria-pressed={layout === "list"}
                  onClick={() => setLayout("list")}
                  className="rounded-full"
                >
                  <List className="size-3.5" aria-hidden="true" />
                  List
                </Button>
              </div>
              <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
                <SheetTrigger
                  className="lg:hidden"
                  render={
                    <Button variant="outline" size="sm" aria-label="Open filters" />
                  }
                >
                  <Filter className="size-4" />
                  Filters
                </SheetTrigger>
                <SheetContent side="left" className="w-full max-w-none p-0 sm:max-w-md" showCloseButton>
                  <SheetTitle className="sr-only">Graph filters</SheetTitle>
                  <div className="flex h-full flex-col gap-3 px-4 pt-10 pb-4">
                    <GraphControls
                      sessions={sessions}
                      types={typeCounts}
                      maxMentions={maxMentions}
                      value={controlsValue}
                      onChange={handleControlsChange}
                    />
                  </div>
                </SheetContent>
              </Sheet>
            </div>
          </div>

          {layout === "graph" && (
            <p className="text-xs text-muted-foreground">
              Scroll to zoom · drag the background to pan · drag a node to move it · or use the List view
            </p>
          )}

          {shownGraph.nodes.length === 0 ? (
            <EmptyState
              icon={SearchX}
              title={
                graphData.nodes.length === 0
                  ? "No entities from this session yet"
                  : "No entities match these filters"
              }
              description={
                graphData.nodes.length === 0
                  ? "Entities appear a few seconds after a signed-in research answer finishes."
                  : "Lower the minimum mentions or turn more entity types back on."
              }
              action={
                graphData.nodes.length === 0 ? (
                  <Button variant="secondary" size="sm" onClick={showAllSessions}>
                    Show all sessions
                  </Button>
                ) : (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => {
                      setHiddenTypes(new Set());
                      setMinMentions(0);
                    }}
                  >
                    Reset filters
                  </Button>
                )
              }
              className="min-h-[420px]"
            />
          ) : layout === "list" ? (
            <EntityTable nodes={shownGraph.nodes} onOpen={handleNodeClick} />
          ) : shownGraph.nodes.length > 100 ? (
            <div className="overflow-hidden rounded-[20px] border border-border bg-[radial-gradient(80%_60%_at_50%_40%,var(--surface-2)_0%,var(--deep)_75%)]">
              <KnowledgeGraphCanvasRenderer
              graph={shownGraph}
              onNodeClick={handleNodeClick}
              onNodeHover={handleNodeHover}
              hoveredId={hoveredId}
            />
            </div>
          ) : (
            <div className="overflow-hidden rounded-[20px] border border-border bg-[radial-gradient(80%_60%_at_50%_40%,var(--surface-2)_0%,var(--deep)_75%)]">
              <KnowledgeGraphSvgRenderer
              graph={shownGraph}
              onNodeClick={handleNodeClick}
              onNodeHover={handleNodeHover}
              hoveredId={hoveredId}
            />
            </div>
          )}

          {layout === "graph" && <GraphLegend types={shownGraph.nodes.map((n) => n.type)} />}

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <span data-testid="graph-counts">
              {shownGraph.nodes.length} nodes • {shownGraph.edges.length} edges
            </span>
            <Button variant="ghost" size="sm" onClick={() => void refetch()}>
              <RefreshCw className="size-4" />
              Refresh
            </Button>
          </div>
        </div>
      </div>

      <EntityDetail
        entity={selectedEntity}
        open={detailOpen}
        onOpenChange={setDetailOpen}
        graph={graphData}
        onSelectRelatedEntity={handleSelectRelatedEntity}
        onClosed={handleDetailClosed}
      />
    </div>
  );
}

/** The graph's entities as a sortable-by-mentions table (keyboard and screen-reader friendly). */
export function EntityTable({ nodes, onOpen }: { nodes: Entity[]; onOpen: (entity: Entity) => void }) {
  const rows = [...nodes].sort((a, b) => b.mention_count - a.mention_count);
  return (
    <div className="overflow-x-auto rounded-[16px] border border-border bg-card">
      <table className="w-full min-w-[520px] border-separate border-spacing-0 text-left text-[13px]">
        <caption className="sr-only">Entities in your knowledge graph, most mentioned first</caption>
        <thead>
          <tr className="text-xs text-muted-foreground">
            <th scope="col" className="w-[44%] border-b border-border px-4 py-3 font-medium">Entity</th>
            <th scope="col" className="border-b border-border px-4 py-3 font-medium">Type</th>
            <th scope="col" className="border-b border-border px-4 py-3 font-medium">Mentions</th>
            <th scope="col" className="border-b border-border px-4 py-3 font-medium">Last seen</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((n, i) => {
            const cell = cn("px-4 py-2.5", i < rows.length - 1 && "border-b border-border");
            const meta = ENTITY_TYPE_COLORS[n.type];
            return (
              <tr key={n.id} className="hover:bg-raised/40">
                <td className={cell}>
                  <button
                    type="button"
                    onClick={() => onOpen(n)}
                    className="text-left font-medium text-foreground hover:text-orchid"
                    aria-label={entityLabel(n)}
                  >
                    {n.name}
                  </button>
                </td>
                <td className={cell}>
                  <span className="inline-flex items-center gap-1.5 capitalize text-muted-foreground">
                    <span aria-hidden="true" className={cn("size-2 rounded-full", meta?.bgClass ?? "bg-muted-foreground")} />
                    {n.type}
                  </span>
                </td>
                <td className={cn(cell, "font-mono text-[12px]")}>{n.mention_count}</td>
                <td className={cn(cell, "font-mono text-[11px] text-muted-foreground")}>
                  {n.last_seen ? formatRelativeTime(n.last_seen) : "—"}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
